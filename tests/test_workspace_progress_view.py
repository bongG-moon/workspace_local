"""Lazy progress history follows the selected request without touching execution."""
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT


@unittest.skipUnless(NODE, "Node.js is required")
class ProgressViewTests(unittest.TestCase):
    def run_case(self, javascript):
        harness = HARNESS.replace(
            "const nodes=new Map();",
            r"""
            Element.prototype.getAttribute=function(name){return this.attributes[name]??null;};
            Element.prototype.contains=function(other){for(let n=other;n;n=n.parent)if(n===this)return true;return false;};
            Element.prototype.insertBefore=function(value,next){value.remove();const index=next?this.children.indexOf(next):this.children.length;value.parent=this;value.isConnected=true;this.children.splice(index,0,value);};
            Element.prototype.getBoundingClientRect=function(){
              if(this.parent?.classList.contains('progress-records')){
                const scroller=this.parent.parent,top=this.parent.children.indexOf(this)*100-scroller.scrollTop;
                return {top,bottom:top+100};
              }
              return {top:0,bottom:this.clientHeight};
            };
            const progressTimers=new Map();let nextProgressTimer=1;
            const nodes=new Map();
            """,
        ).replace(
            "setInterval(){},setTimeout(){return 1;},clearTimeout(){},",
            "setInterval(){},setTimeout(fn,delay){const id=nextProgressTimer++;progressTimers.set(id,{fn,delay});return id;},clearTimeout(id){progressTimers.delete(id);},",
        ).replace(
            "const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,",
            "const context={assert,console,URLSearchParams,AbortController,Date,Map,Set,progressTimers,"
            "flushProgress:async()=>{for(let i=0;i<12;i++)await Promise.resolve();},"
            "runProgressTimer:async()=>{const next=progressTimers.entries().next().value;assert.ok(next,'Expected refresh timer');progressTimers.delete(next[0]);next[1].fn();for(let i=0;i<12;i++)await Promise.resolve();},",
        ).replace(
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
            "vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'progress-view.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'tool-activity.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[6],'utf8'),context,{filename:'execution-view.js'});",
        )
        setup = r"""
          active={id:'A',state:'running',workspace:'C:/task',messages:[],lastRunId:'run-a'};
          const progress=WorkspaceProgressView,host=$('progress-view'),detail=host.querySelector('details');
          const meta=(count,lastSeq=count,revision=count)=>({count,lastSeq,revision,available:count>0,truncated:false});
          const record=(seq,text='actual report '+seq,runId='run-a')=>({seq,runId,time:1700000000,kind:'assistant',title:'실제 설명',text});
          const page=(records,more=false,extra={})=>({records,hasMore:more,nextBefore:more?records[0].seq:null,progress:meta(records.at(-1)?.seq||0),...extra});
          const find=selector=>host.querySelector(selector);
          const buttons=()=>{const result=[];const visit=node=>{if(node.tagName==='BUTTON')result.push(node);for(const child of node.children||[])visit(child);};visit(host);return result;};
          const button=label=>{const result=buttons().find(node=>node.textContent===label);assert.ok(result,'Missing button '+label);return result;};
          const calls=[];api=async(path,data,signal)=>{calls.push({path,data,signal});return page([]);};
          progress.reset('A',meta(0),'run-a');
          WorkspaceExecutionView.reset('A');
        """
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), setup + javascript,
             str(ROOT / "local_app/web/progress-view.js"), str(ROOT / "local_app/web/tool-activity.js"),
             str(ROOT / "local_app/web/execution-view.js")],
            input=harness, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_collapsed_metadata_never_fetches_or_changes_approval_focus_and_scroll(self):
        self.run_case(r"""
          const request=el('section','approval');$('requests').append(request);active.state='approval';setStatus('approval');
          $('prompt').focus();const area=$('work-area');area.scrollTop=9;area.scrollHeight=200;area.clientHeight=100;
          for(let i=1;i<30;i++)handleEvent({type:'progress_changed',data:{runId:'run-a',progress:meta(i)}});
          assert.equal(calls.length,0);assert.equal(progressTimers.size,0);assert.equal(find('.progress-body').children.length,0);
          assert.equal(find('.progress-count').textContent,'29개 기록');assert.equal(active.state,'approval');
          assert.equal($('status-text').textContent,statusLabels.approval);assert.equal(document.activeElement,$('prompt'));
          assert.equal(area.scrollTop,9);assert.equal($('requests').children[0],request);
        """)

    def test_disclosure_native_and_programmatic_changes_keep_labels_and_lazy_lifecycle(self):
        self.run_case(r"""(async()=>{
          const summary=find('.progress-summary'),label=find('.disclosure-action');
          assert.equal(label.textContent,'펼치기');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 펼치기');
          assert.equal(summary.querySelector('button'),null);assert.equal(calls.length,0);
          detail.open=true;detail.ontoggle();await flushProgress();
          assert.equal(label.textContent,'접기');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 접기');
          assert.equal(calls.length,1);
          detail.open=false;detail.ontoggle();
          assert.equal(label.textContent,'펼치기');assert.equal(find('.progress-body').children.length,0);
          progress.open('run-a');await flushProgress();
          assert.equal(label.textContent,'접기');assert.equal(summary.getAttribute('aria-label'),'선택한 요청 기록 접기');
          progress.metadata(meta(20));assert.equal(label.textContent,'접기');
          progress.close();assert.equal(label.textContent,'펼치기');assert.equal(progressTimers.size,0);
          progress.open('run-b');await flushProgress();progress.reset('B',meta(0),'run-b');
          assert.equal(label.textContent,'펼치기');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 펼치기');
          assert.equal(detail.open,false);assert.equal(find('.progress-body').children.length,0);
        })()""")

    def test_literal_reports_are_lazy_filtered_and_long_text_expands(self):
        self.run_case(r"""(async()=>{
          const danger='<img src=x onerror=alert(1)>',text=danger+'x'.repeat(60000);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([{...record(1,text),kind:'tool_result',tool:'Read',parentToolUseId:'agent-1',truncated:true}]);};
          progress.open('run-a');await flushProgress();
          assert.equal(calls.length,1);assert.match(calls[0].path,/limit=50&runId=run-a/);assert.equal(calls[0].data,undefined);
          assert.equal(find('.progress-records').children.length,1);assert.equal(find('.progress-record-text').textContent.length,1400);
          assert.ok(find('.progress-record-text').textContent.startsWith(danger));assert.equal(host.querySelector('img'),null);
          assert.equal(find('.progress-child').textContent,'추가 작업자의 보고');assert.equal(find('.progress-tool').querySelector('.tool-name').textContent,'Read');
          button('내용 더 보기').onclick();assert.equal(find('.progress-record-text').textContent,text);
          button('내용 접기').onclick();assert.equal(find('.progress-record-text').textContent.length,1400);
          progress.close();assert.equal(find('.progress-body').children.length,0);assert.equal(detail.open,false);
          progress.metadata(meta(2));assert.equal(progressTimers.size,0);assert.equal(calls.length,1);
        })()""")

    def test_tool_kinds_preserve_raw_input_and_legacy_request_scope_without_eager_reads(self):
        self.run_case(r"""(async()=>{
          const raw='{"skill":"company:report","args":"<img src=x onerror=alert(1)>"}';
          const names=['Skill','mcp__research_server__search-docs','SkillRunner'];
          const expected=['skill','mcp','tool'],labels=['스킬','MCP','도구'];
          active.toolActivity=[...names.map((tool,index)=>({id:'old-'+index,runId:'old-run',tool,
            target:index===0?'company:report':'',action:'도구 사용',state:'completed'})),
            {id:'new',runId:'run-a',tool:'Bash',target:'new task',action:'명령 실행',state:'running'}];
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page(path.includes('runId=old-run')?[]:
            names.map((tool,index)=>({...record(index+1,index===0?raw:'literal output'),kind:'tool_input',tool})));};
          progress.metadata(meta(3));assert.equal(calls.length,0);assert.equal(find('.progress-body').children.length,0);
          progress.open('run-a');await flushProgress();
          const detailed=find('.progress-records').children.filter(node=>!node.classList.contains('progress-legacy-record'));
          detailed.forEach((item,index)=>{
            const label=item.querySelector('.progress-tool');
            assert.equal(label.dataset.toolKind,expected[index]);
            assert.equal(label.querySelector('.tool-category-label').textContent,labels[index]);
            assert.equal(label.querySelector('.tool-name').textContent,names[index]);
          });
          const input=detailed[0].querySelector('.progress-record-text');
          assert.equal(input.textContent,raw);assert.equal(input.dataset.toolKind,undefined);assert.equal(input.children.length,0);
          assert.equal(host.querySelector('img'),null);assert.match(calls[0].path,/runId=run-a/);
          progress.open('old-run');await flushProgress();
          const old=find('.progress-records').children.filter(node=>node.classList.contains('progress-legacy-record'));assert.equal(old.length,3);
          old.forEach((item,index)=>{
            const label=item.querySelector('.progress-tool');
            assert.equal(label.dataset.toolKind,expected[index]);assert.equal(label.querySelector('.tool-name').textContent,names[index]);
          });
          assert.equal(old[0].querySelector('.progress-record-text').textContent,'company:report');
          assert.equal(old[0].querySelector('.progress-record-text').dataset.toolKind,'skill');
          assert.equal(old[0].querySelector('.progress-state-label').textContent,'결과 수신');
          assert.equal(calls.length,2);assert.match(calls[1].path,/runId=old-run/);assert.ok(calls.every(call=>call.data===undefined));
          progress.close();progress.metadata(meta(4));assert.equal(calls.length,2);assert.equal(progressTimers.size,0);
        })()""")

    def test_request_all_request_titles_and_accessible_scope_follow_the_selected_filter(self):
        self.run_case(r"""(async()=>{
          const summary=find('.progress-summary'),title=find('.progress-title');
          assert.equal(title.textContent,'전체 기록');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 펼치기');
          progress.open('old-run');await flushProgress();
          assert.equal(title.textContent,'요청 기록');assert.equal(summary.getAttribute('aria-label'),'선택한 요청 기록 접기');
          assert.match(calls.at(-1).path,/runId=old-run/);assert.equal(find('.progress-scope').textContent,'선택한 요청의 기록');
          button('전체 기록').onclick();await flushProgress();
          assert.equal(title.textContent,'전체 기록');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 접기');
          assert.ok(!calls.at(-1).path.includes('runId='));assert.equal(find('.progress-scope').textContent,'이 업무의 전체 기록');
          button('이번 요청').onclick();await flushProgress();
          assert.equal(title.textContent,'요청 기록');assert.equal(summary.getAttribute('aria-label'),'선택한 요청 기록 접기');
          assert.match(calls.at(-1).path,/runId=run-a/);progress.close();
          assert.equal(title.textContent,'요청 기록');assert.equal(summary.getAttribute('aria-label'),'선택한 요청 기록 펼치기');
          progress.reset('B',meta(0),'run-b');
          assert.equal(title.textContent,'전체 기록');assert.equal(summary.getAttribute('aria-label'),'업무 전체 기록 펼치기');
          assert.equal(calls.length,3);assert.equal(progressTimers.size,0);
        })()""")

    def test_revision_updates_same_record_without_losing_expanded_text_or_focus(self):
        self.run_case(r"""(async()=>{
          let text='a'.repeat(2000),revision=1;api=async()=>page([record(1,text)],false,{progress:meta(1,1,revision)});
          progress.open();await flushProgress();button('내용 더 보기').onclick();button('내용 접기').focus();
          text+='new actual progress';revision=2;progress.metadata(meta(1,1,2));await runProgressTimer();
          assert.equal(find('.progress-record-text').textContent,text);assert.equal(find('.progress-records').children.length,1);
          assert.equal(document.activeElement,button('내용 접기'));assert.equal(button('내용 접기').getAttribute('aria-expanded'),'true');
        })()""")

    def test_metadata_bursts_and_inflight_changes_use_one_followup_request(self):
        self.run_case(r"""(async()=>{
          let reply;api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise(resolve=>reply=resolve);};
          progress.open();for(let i=1;i<=20;i++)progress.metadata(meta(i));
          assert.equal(calls.length,1);assert.equal(progressTimers.size,0);
          reply(page([record(1)],false,{progress:meta(1)}));await flushProgress();
          assert.equal(find('.progress-count').textContent,'20개 기록');assert.equal(progressTimers.size,1);
          await runProgressTimer();assert.equal(calls.length,2);
          reply(page([record(20)],false,{progress:meta(20)}));await flushProgress();assert.equal(progressTimers.size,0);
          for(let i=21;i<=40;i++)progress.metadata(meta(i));assert.equal(progressTimers.size,1);
          progress.close();assert.equal(progressTimers.size,0);
        })()""")

    def test_session_and_request_switch_abort_and_ignore_stale_responses(self):
        self.run_case(r"""(async()=>{
          const replies=[];api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise(resolve=>replies.push(resolve));};
          progress.open('run-a');progress.open('run-b');assert.equal(calls[0].signal.aborted,true);
          replies[0](page([record(1,'wrong run')]));await flushProgress();assert.equal(find('.progress-records').children.length,0);
          replies[1](page([record(2,'right run','run-b')]));await flushProgress();assert.equal(find('.progress-record-text').textContent,'right run');
          progress.open('run-a');progress.reset('B',meta(0),'run-b');assert.equal(calls[2].signal.aborted,true);
          replies[2](page([record(3,'wrong session')]));await flushProgress();assert.equal(find('.progress-body').children.length,0);
          assert.equal(detail.open,false);progress.reset();assert.equal(host.hidden,true);
        })()""")

    def test_scrolling_away_during_request_keeps_reading_position(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([record(1)]);progress.open();await flushProgress();
          const scroller=find('.progress-scroll');scroller.scrollHeight=1000;scroller.clientHeight=100;scroller.scrollTop=900;
          let reply;api=()=>new Promise(resolve=>reply=resolve);progress.metadata(meta(2));await runProgressTimer();
          scroller.scrollTop=17;reply(page([record(1),record(2)]));await flushProgress();
          assert.equal(scroller.scrollTop,17);assert.equal(find('.progress-records').children.length,1);
          assert.equal(button('새 기록 보기').hidden,false);
          api=async()=>page([record(2)]);button('새 기록 보기').onclick();await flushProgress();assert.equal(scroller.scrollTop,1000);
        })()""")

    def test_older_pagination_is_exclusive_bounded_and_keeps_the_visible_anchor(self):
        self.run_case(r"""(async()=>{
          let last=350;api=async(path)=>{calls.push({path});const match=path.match(/before=(\d+)/),end=match?Number(match[1])-1:last;
            return page(Array.from({length:50},(_,i)=>record(end-49+i)),end>50,{progress:meta(last)});};
          progress.open();await flushProgress();const scroller=find('.progress-scroll');
          Object.defineProperty(scroller,'scrollHeight',{get:()=>find('.progress-records').children.length*100});
          for(let i=0;i<5;i++){scroller.scrollTop=20;button('이전 기록 50개 보기').onclick();await flushProgress();assert.equal(scroller.scrollTop,5020);}
          const seqs=[...find('.progress-records').children].map(row=>Number(row.dataset.seq));
          assert.equal(seqs.length,250);assert.equal(new Set(seqs).size,250);assert.equal(seqs[0],51);assert.equal(seqs.at(-1),300);
          assert.match(calls[1].path,/before=301/);const previous=calls.length;progress.metadata(meta(351));await runProgressTimer();
          assert.equal(calls.length,previous);assert.equal(button('새 기록 보기').hidden,false);
          last=351;button('새 기록 보기').onclick();await flushProgress();assert.equal(find('.progress-records').children.length,50);
          assert.equal(find('.progress-records').children.at(-1).dataset.seq,'351');
        })()""")

    def test_old_history_notice_and_errors_are_visible_and_retry_is_explicit(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([],false,{notice:'이전 버전에서 수행한 상세 기록은 없습니다.',progress:meta(0)});
          progress.open();await flushProgress();assert.equal(find('.progress-note').textContent,'이전 버전에서 수행한 상세 기록은 없습니다.');assert.equal(find('.progress-state').textContent,'');
          progress.close();api=async()=>{throw Error('연결 확인 필요');};progress.open();await flushProgress();
          assert.equal(find('.progress-state').textContent,'연결 확인 필요');assert.equal(button('다시 확인').hidden,false);
          assert.equal(progressTimers.size,0);api=async()=>page([record(1)]);button('다시 확인').onclick();await flushProgress();
          assert.equal(find('.progress-records').children.length,1);
        })()""")

    def test_old_tool_summary_is_preserved_when_a_mixed_session_has_no_run_log(self):
        self.run_case(r"""(async()=>{
          active.toolActivity=[{id:'old',runId:'old-run',tool:'Read',action:'자료 읽기',target:'old.csv',state:'completed'},
            {id:'new',runId:'run-a',tool:'Bash',action:'확인',target:'new task',state:'running'}];
          api=async(path)=>path.includes('runId=old-run')?page([],false,{progress:meta(3),notice:'이 요청은 상세 기록이 없습니다.'}):page([record(3,'new actual result')]);
          progress.reset('A',meta(3),'run-a');progress.open('old-run');await flushProgress();
          const legacy=find('.progress-legacy-record');assert.match(legacy.querySelector('.progress-source-note').textContent,/이전 버전/);
          assert.equal(legacy.querySelector('.progress-record-text').textContent,'old.csv');assert.equal(find('.progress-records').children.length,1);
          progress.open('run-a');await flushProgress();assert.equal(find('.progress-legacy'),null);
          assert.equal(find('.progress-record-text').textContent,'new actual result');
        })()""")

    def test_explicit_open_reveals_only_inside_work_area_without_outer_page_scroll(self):
        self.run_case(r"""(async()=>{
          host.scrollIntoView=()=>{throw Error('Outer document must not scroll');};
          const area=$('work-area');area.scrollHeight=1500;area.clientHeight=200;area.scrollTop=0;
          area.getBoundingClientRect=()=>({top:40,bottom:240});let panelHeight=100;
          host.getBoundingClientRect=()=>({top:340-area.scrollTop,bottom:340+panelHeight-area.scrollTop});
          let focusOptions;detail.querySelector('summary').focus=options=>{focusOptions=options;};
          let reply;api=()=>new Promise(resolve=>reply=resolve);progress.open();
          assert.equal(area.scrollTop,200);assert.equal(focusOptions.preventScroll,true);
          panelHeight=160;reply(page([record(1)]));await flushProgress();assert.equal(area.scrollTop,260);
          area.scrollTop=7;progress.metadata(meta(2));api=async()=>page([record(2)]);await runProgressTimer();assert.equal(area.scrollTop,7);
          panelHeight=400;button('최신 내용 보기').onclick();await flushProgress();assert.equal(area.scrollTop,300);
        })()""")

    def test_existing_tool_openers_use_one_reader_with_request_filter(self):
        self.run_case(r"""(async()=>{
          const conversation=$('conversation');conversation.insertBefore=function(value,next){value.remove();const index=next?this.children.indexOf(next):this.children.length;value.parent=this;this.children.splice(index,0,value);};
          WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([]);
          WorkspaceToolActivity.render({id:'tool',runId:'run-a',tool:'Read',state:'running',action:'자료 읽기'});
          api=async(path)=>{calls.push({path});return page([record(1)]);};$('tool-activity-open').onclick();await flushProgress();
          assert.match(calls[0].path,/runId=run-a/);assert.equal($('tool-activity-open').textContent,'요청 기록');
          const card=conversation.children[0];assert.equal(card.querySelector('details'),null);assert.equal(card.querySelector('ol').children.length,1);
          progress.close();card.querySelector('.tool-activity-details-open').onclick();await flushProgress();assert.equal(detail.open,true);
          $('progress-open').onclick();await flushProgress();assert.ok(!calls.at(-1).path.includes('runId='));assert.equal(host.querySelector('details'),detail);
          showHome();assert.equal(host.hidden,true);assert.equal(find('.progress-body').children.length,0);
        })()""")

    def test_catalog_blocks_programmatic_and_native_open_until_conversation_returns(self):
        self.run_case(r"""(async()=>{
          let catalog=true;globalThis.WorkspaceCapabilities={isOpen:()=>catalog};
          const area=$('work-area');area.scrollTop=43;area.clientHeight=100;
          host.getBoundingClientRect=()=>({top:400,bottom:500});$('capabilities-search').focus();
          assert.equal(progress.open('run-a'),false);assert.equal(calls.length,0);
          detail.open=true;detail.ontoggle();await flushProgress();
          assert.equal(find('.progress-body').children.length,0);assert.equal(calls.length,0);
          progress.metadata(meta(8));assert.equal(progressTimers.size,0);
          assert.equal(area.scrollTop,43);assert.equal(document.activeElement,$('capabilities-search'));
          catalog=false;assert.equal(progress.open('run-a'),true);await flushProgress();
          assert.equal(calls.length,1);assert.match(calls[0].path,/id=A.*runId=run-a/);
          assert.equal(detail.open,true);assert.notEqual(area.scrollTop,43);
        })()""")

    def test_deferred_reveal_does_not_scroll_catalog_after_detail_response(self):
        self.run_case(r"""(async()=>{
          let catalog=false;globalThis.WorkspaceCapabilities={isOpen:()=>catalog};
          const frames=[];globalThis.requestAnimationFrame=callback=>frames.push(callback);
          const area=$('work-area');area.clientHeight=100;area.scrollTop=0;
          area.getBoundingClientRect=()=>({top:0,bottom:100});
          host.getBoundingClientRect=()=>({top:400-area.scrollTop,bottom:500-area.scrollTop});
          api=async()=>page([record(1)]);progress.open();await flushProgress();
          assert.ok(frames.length>0,'The completed detail response must queue a reveal');
          catalog=true;area.scrollTop=37;$('capabilities-search').focus();
          for(const frame of frames)frame();
          assert.equal(area.scrollTop,37);assert.equal(document.activeElement,$('capabilities-search'));
          progress.close();assert.equal(find('.progress-body').children.length,0);
          assert.equal(progressTimers.size,0);
        })()""")

    def test_malformed_or_foreign_request_records_never_replace_valid_rows(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([record(1,'wrong','run-b')]);progress.open('run-a');await flushProgress();
          assert.equal(find('.progress-records').children.length,0);assert.match(find('.progress-state').textContent,/응답/);
          api=async()=>page([record(1)],true,{nextBefore:2});button('다시 확인').onclick();await flushProgress();
          assert.equal(find('.progress-records').children.length,0);assert.match(find('.progress-state').textContent,/이전 진행/);
        })()""")

    def test_saved_execution_details_survive_missing_run_log_and_stay_request_scoped(self):
        self.run_case(r"""(async()=>{
          const danger='<img src=x onerror=alert(1)>';
          active.state='done';active.executions=[
            {id:'old-command',runId:'old-run',tool:'Bash',state:'completed',command:'echo old '+danger,output:'old command output'},
            {id:'new-command',runId:'run-a',tool:'Bash',state:'completed',command:'echo newer',output:'newer output'}];
          active.toolActivity=[{id:'old-tool',runId:'old-run',tool:'Read',action:'자료 읽기',target:'old.csv',state:'completed'}];
          WorkspaceExecutionView.reset('A');WorkspaceExecutionView.restore(active.executions,[]);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([],false,{progress:meta(3),notice:'이 요청은 상세 기록이 없습니다.'});};
          progress.reset('A',meta(3),'run-a');progress.open('old-run');await flushProgress();
          const supplement=find('.progress-records');assert.ok(supplement);assert.equal(find('.progress-executions'),null);
          assert.equal(supplement.querySelector('.progress-execution-command').textContent,'echo old '+danger);
          assert.equal(supplement.querySelector('.progress-execution-output').textContent,'old command output');
          assert.equal(supplement.querySelector('img'),null);
          assert.equal(find('.progress-legacy-record').querySelector('.progress-record-text').textContent,'old.csv');
          const texts=node=>[node.textContent||'',...(node.children||[]).map(texts)].join(' ');
          assert.doesNotMatch(texts(supplement),/newer/);
          assert.equal(calls.length,1);assert.match(calls[0].path,/runId=old-run/);assert.equal(calls[0].data,undefined);
          progress.open('run-a');await flushProgress();
          assert.equal(find('.progress-execution-output').textContent,'newer output');assert.equal(find('.progress-legacy-record'),null);
        })()""")

    def test_live_execution_replacement_is_accessible_while_progress_read_waits_or_fails(self):
        self.run_case(r"""(async()=>{
          active.executions=[];WorkspaceExecutionView.reset('A');
          const command={id:'shell',runId:'run-a',tool:'Bash',state:'requested',command:'echo newly received'};
          handleEvent({type:'execution',data:command});
          handleEvent({type:'execution',data:{...command,state:'completed',output:'fresh output'}});
          let rejectRead;api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise((resolve,reject)=>rejectRead=reject);};
          progress.open('run-a');
          assert.equal(find('.progress-execution-command').textContent,command.command);
          assert.equal(find('.progress-execution-output').textContent,'fresh output');
          rejectRead(Error('상세 기록 읽기 실패'));await flushProgress();
          assert.equal(find('.progress-execution-output').textContent,'fresh output');
          assert.match(find('.progress-state').textContent,/상세 기록 읽기 실패/);assert.equal(button('다시 확인').hidden,false);
          assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
          active={id:'B',state:'done',messages:[],executions:[]};WorkspaceExecutionView.reset('B');progress.reset('B',meta(0),'run-b');
          assert.equal(find('.progress-body').children.length,0);
          api=async()=>page([]);progress.open('run-b');await flushProgress();
          assert.equal(find('.progress-execution-output'),null);
        })()""")

    def test_detailed_log_and_saved_command_use_one_timeline_without_a_supplement(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'shell',runId:'run-a',tool:'Bash',state:'completed',command:'echo retained',output:'retained output'}];
          WorkspaceExecutionView.reset('A');WorkspaceExecutionView.restore(active.executions,[]);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([record(1,'detailed tool result')]);};
          progress.open('run-a');await flushProgress();
          assert.equal(find('.progress-records').children.length,2);
          assert.equal(find('.progress-executions'),null);assert.equal(find('.progress-execution-details'),null);
          assert.equal(find('.progress-execution-command').textContent,'echo retained');
          assert.equal(find('.progress-execution-output').textContent,'retained output');
          assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
        })()""")

    def test_compact_run_hides_duplicate_footer_but_preserves_all_history_and_pruned_fallback(self):
        self.run_case(r"""(async()=>{
          WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([]);
          WorkspaceToolActivity.render({id:'tool',runId:'run-a',tool:'Read',state:'completed',action:'자료 읽기'});
          assert.equal(WorkspaceToolActivity.hasCompactRun('run-a'),false);assert.equal(host.hidden,false);
          setStatus('done');assert.equal(WorkspaceToolActivity.hasCompactRun('run-a'),true);assert.equal(host.hidden,true);
          assert.equal(calls.length,0);assert.equal(progressTimers.size,0);
          const card=$('conversation').querySelector('.tool-activity-card');
          card.querySelector('.tool-activity-records-open').onclick();await flushProgress();
          assert.equal(host.hidden,false);assert.match(calls.at(-1).path,/runId=run-a/);
          progress.close();assert.equal(host.hidden,true);
          $('progress-open').onclick();await flushProgress();
          assert.equal(host.hidden,false);assert.ok(!calls.at(-1).path.includes('runId='));
          progress.close();card.remove();progress.currentRun('run-a');
          assert.equal(WorkspaceToolActivity.hasCompactRun('run-a'),false);assert.equal(host.hidden,false);
          assert.equal(calls.length,2);assert.equal(progressTimers.size,0);
        })()""")

    def test_shell_call_and_result_are_one_card_without_repeating_saved_or_legacy_records(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'Get-ChildItem',description:'파일 확인',timeout:5000,extra:{keep:'literal'}});
          active.executions=[{id:'shell-a',runId:'run-a',tool:'PowerShell',command:'Get-ChildItem',output:'file.csv',state:'completed'}];
          active.toolActivity=[{id:'shell-a',runId:'run-a',tool:'PowerShell',state:'completed',action:'중복 명령'}];
          const shell=(seq,kind,text)=>({...record(seq,text),kind,tool:'PowerShell',toolUseId:'shell-a'});
          api=async()=>page([record(1,'먼저 확인합니다'),shell(2,'tool_input',raw),{...shell(3,'tool_result','file.csv'),isError:false},record(4,'확인했습니다')]);
          progress.open('run-a');await flushProgress();const list=find('.progress-records');assert.equal(list.children.length,3);
          const card=list.children[1];assert.ok(card.classList.contains('progress-command-record'));assert.equal(card.dataset.executionState,'completed');
          assert.equal(card.querySelector('.progress-execution-command').textContent,'Get-ChildItem');assert.equal(card.querySelector('.progress-execution-output').textContent,'file.csv');
          const details=card.querySelector('.progress-call-details');assert.equal(details.open,false);assert.equal(details.querySelector('pre'),null);
          details.open=true;details.ontoggle();assert.equal(details.querySelector('pre').textContent,raw);
          assert.equal(find('.progress-executions'),null);assert.equal(find('.progress-legacy-record'),null);
          assert.equal(calls.length,0); // This fixture API returns data without issuing a real request.
        })()""")

    def test_shell_pairing_never_guesses_from_command_text_or_crosses_run_parent_or_tool(self):
        self.run_case(r"""(async()=>{
          const call=(seq,id,run='run-a',parent='',tool='Bash')=>({...record(seq,'{"command":"echo same"}',run),kind:'tool_input',tool,toolUseId:id,parentToolUseId:parent});
          const result=(seq,id,run='run-a',parent='',tool='Bash')=>({...record(seq,'output '+seq,run),kind:'tool_result',tool,toolUseId:id,parentToolUseId:parent,isError:false});
          api=async()=>page([call(1,'one'),result(2,'two'),call(3,'one','run-b'),result(4,'one','run-b'),call(5,'one','run-a','child'),result(6,'one','run-a','child'),result(7,'one','run-a','','PowerShell')]);
          progress.open();await flushProgress();const commands=find('.progress-records').children;
          assert.equal(commands.length,5);assert.equal(new Set(commands.map(node=>node.dataset.commandKey)).size,5);
          assert.equal(commands[0].querySelector('.progress-execution-output'),null);
          assert.match(commands.find(node=>node.querySelector('.progress-child'))?.querySelector('.progress-execution-output').textContent,/output 6/);
        })()""")

    def test_companion_pairs_cross_page_boundaries_without_changing_cursor_or_duplicating_cards(self):
        self.run_case(r"""(async()=>{
          const input={...record(10,'{"command":"echo boundary"}'),kind:'tool_input',tool:'Bash',toolUseId:'boundary'};
          const result={...record(61,'boundary output'),kind:'tool_result',tool:'Bash',toolUseId:'boundary',isError:false};
          api=async(path)=>{calls.push({path});return path.includes('before=61')?page([input,record(11)],false,{companions:[result]}):page([result,record(62)],true,{nextBefore:61,companions:[input]});};
          progress.open();await flushProgress();assert.equal(find('.progress-records').children.length,2);
          assert.equal(find('.progress-execution-command').textContent,'echo boundary');assert.equal(find('.progress-execution-output').textContent,'boundary output');
          button('이전 기록 50개 보기').onclick();await flushProgress();assert.match(calls[1].path,/before=61/);
          const commands=find('.progress-records').children.filter(node=>node.classList.contains('progress-command-record'));
          assert.equal(commands.length,1);assert.equal(find('.progress-records').children.length,3);assert.equal(commands[0].querySelector('.progress-execution-output').textContent,'boundary output');
        })()""")

    def test_evicted_primary_result_is_retained_only_as_its_visible_input_companion(self):
        self.run_case(r"""(async()=>{
          const input={...record(125,'{"command":"echo retained result"}'),kind:'tool_input',tool:'Bash',toolUseId:'old-shell'};
          const result={...record(255,'original result'),kind:'tool_result',tool:'Bash',toolUseId:'old-shell',isError:false};
          api=async(path)=>{const before=Number(path.match(/before=(\d+)/)?.[1]||301),end=before-1;
            const records=Array.from({length:50},(_,i)=>{const seq=end-49+i;return seq===125?input:seq===255?result:record(seq);});
            return page(records,end>50,{progress:meta(300),companions:end===300?[input]:end===150?[result]:[]});};
          progress.open();await flushProgress();for(let i=0;i<5;i++){button('이전 기록 50개 보기').onclick();await flushProgress();}
          const card=find('.progress-command-record');assert.ok(card);assert.equal(card.dataset.executionState,'completed');assert.equal(card.querySelector('.progress-execution-output').textContent,'original result');
          assert.ok(find('.progress-records').children.length<=250);
          button('최신 내용 보기').onclick();await flushProgress();assert.equal(find('.progress-execution-output').textContent,'original result');
        })()""")

    def test_explicit_empty_success_error_pending_and_interrupted_keep_distinct_meaning(self):
        self.run_case(r"""(async()=>{
          const input=id=>({...record(id,'{"command":"echo state"}'),kind:'tool_input',tool:'Bash',toolUseId:'state-'+id});
          api=async()=>page([input(1),{...record(2,''),kind:'tool_result',tool:'Bash',toolUseId:'state-1',isError:false},input(3),{...record(4,''),kind:'tool_result',tool:'Bash',toolUseId:'state-3',isError:true},input(5)]);
          progress.open('run-a');await flushProgress();let list=find('.progress-records').children;
          assert.equal(list[0].dataset.executionState,'completed');assert.match(list[0].querySelector('.progress-note').textContent,/출력 없이 완료/);
          assert.equal(list[1].dataset.executionState,'error');assert.match(list[1].querySelector('.progress-note').textContent,/오류 내용은 저장되지/);
          assert.equal(list[2].dataset.executionState,'requested');assert.match(list[2].querySelector('.progress-note').textContent,/기다리고/);
          active.state='done';progress.activityChanged();list=find('.progress-records').children;
          assert.equal(list[2].dataset.executionState,'interrupted');assert.match(list[2].querySelector('.progress-note').textContent,/완료 결과를 확인하지/);
        })()""")

    def test_unknown_result_does_not_invent_success_and_missing_input_stays_visible(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([{...record(1,'literal received output'),kind:'tool_result',tool:'Bash',toolUseId:'unknown'}]);
          progress.open('run-a');await flushProgress();const card=find('.progress-command-record');
          assert.equal(card.dataset.executionState,'received');assert.equal(card.querySelector('.progress-execution-output').textContent,'literal received output');
          assert.match(card.querySelector('.progress-note').textContent,/호출 정보/);
        })()""")

    def test_sanitized_progress_is_authoritative_and_full_extra_input_fields_are_literal(self):
        self.run_case(r"""(async()=>{
          const danger='<img src=x onerror=alert(1)>',raw=JSON.stringify({command:'echo [redacted]',description:'안전한 표시',timeout:99,extra:danger});
          active.executions=[{id:'safe',runId:'run-a',tool:'Bash',command:'echo RAW_SECRET',output:'RAW_SECRET',state:'completed'}];
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'safe'}, {...record(2,'[redacted]'),kind:'tool_result',tool:'Bash',toolUseId:'safe',isError:false}]);
          progress.open('run-a');await flushProgress();const card=find('.progress-command-record');
          assert.equal(card.querySelector('.progress-execution-command').textContent,'echo [redacted]');assert.equal(card.querySelector('.progress-execution-output').textContent,'[redacted]');
          const details=card.querySelector('.progress-call-details');assert.equal(details.querySelector('pre'),null);details.open=true;details.ontoggle();
          assert.equal(details.querySelector('pre').textContent,raw);assert.equal(host.querySelector('img'),null);
          assert.equal(card.querySelector('.progress-source-note'),null);
        })()""")

    def test_live_saved_fallback_keeps_empty_run_legacy_and_deduplicates_only_identical_root_tool(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'historic',tool:'Bash',command:'echo no-run',output:'legacy output',state:'completed',startedAt:10},
            {id:'child-shared',runId:'run-a',tool:'Bash',command:'echo root',output:'root output',state:'completed',startedAt:20}];
          active.toolActivity=[{id:'historic',tool:'Bash',action:'old duplicate',state:'completed'},
            {id:'child-shared',runId:'run-a',tool:'Bash',parentToolUseId:'parent',action:'child summary',state:'completed'},
            {id:'read',runId:'run-a',tool:'Read',target:'keep.txt',state:'completed'}];
          api=async()=>{throw Error('isolated read failed');};progress.open();await flushProgress();
          const list=find('.progress-records').children;assert.equal(list.length,4);assert.equal(list.filter(node=>node.classList.contains('progress-command-record')).length,2);
          assert.ok(list.some(node=>node.querySelector('.progress-execution-command')?.textContent==='echo no-run'));
          assert.equal(list.filter(node=>node.classList.contains('progress-legacy-record')).length,2);
          progress.open('run-a');await flushProgress();assert.equal(find('.progress-records').children.length,3);
        })()""")

    def test_pair_refresh_preserves_expanded_output_call_details_and_focused_control(self):
        self.run_case(r"""(async()=>{
          let output='x'.repeat(2000),revision=1;
          api=async()=>page([{...record(1,'{"command":"echo long"}'),kind:'tool_input',tool:'Bash',toolUseId:'long'},
            {...record(2,output),kind:'tool_result',tool:'Bash',toolUseId:'long',isError:false}],false,{progress:meta(2,2,revision)});
          progress.open('run-a');await flushProgress();const original=find('.progress-command-record');const call=original.querySelector('.progress-call-details');call.open=true;call.ontoggle();
          button('내용 더 보기').onclick();button('내용 접기').focus();output+=' newer';revision=2;progress.metadata(meta(2,2,revision));await runProgressTimer();
          const card=find('.progress-command-record');assert.equal(card.querySelector('.progress-execution-output').textContent,output);assert.equal(card.querySelector('.progress-call-details').open,true);
          assert.equal(document.activeElement,button('내용 접기'));assert.equal(find('.progress-records').children.length,1);
        })()""")

    def test_unchanged_metadata_does_not_regroup_stringify_or_rebuild_large_output_cards(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([{...record(1,'{"command":"echo large"}'),kind:'tool_input',tool:'Bash',toolUseId:'large'},
            {...record(2,'x'.repeat(60000)),kind:'tool_result',tool:'Bash',toolUseId:'large',isError:false}]);
          progress.open('run-a');await flushProgress();const card=find('.progress-command-record'),original=JSON.stringify;let serializations=0,heightReads=0;
          Object.defineProperty(find('.progress-scroll'),'scrollHeight',{get:()=>{heightReads++;return 100;}});
          JSON.stringify=(...args)=>{serializations++;return original(...args);};
          for(let i=0;i<30;i++){progress.metadata(meta(2));progress.activityChanged();}
          JSON.stringify=original;assert.equal(serializations,0);assert.equal(heightReads,0);assert.equal(find('.progress-command-record'),card);assert.equal(progressTimers.size,0);
        })()""")

    def test_foreign_companion_is_rejected_without_replacing_existing_timeline(self):
        self.run_case(r"""(async()=>{
          const input={...record(1,'{"command":"echo one"}'),kind:'tool_input',tool:'Bash',toolUseId:'one'};
          api=async()=>page([input]);progress.open('run-a');await flushProgress();const card=find('.progress-command-record');
          api=async()=>page([input],false,{companions:[{...record(9,'wrong'),kind:'tool_result',tool:'Bash',toolUseId:'other',isError:false}]});
          button('최신 내용 보기').onclick();await flushProgress();assert.equal(find('.progress-command-record'),card);assert.match(find('.progress-state').textContent,/명령 기록의 응답/);
          assert.equal(find('.progress-execution-output'),null);
        })()""")

    def test_malformed_or_truncated_input_is_preserved_without_command_text_guessing(self):
        self.run_case(r"""(async()=>{
          const raw='{"command":"cut off <script>alert(1)</script>';
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'cut',truncated:true},
            {...record(2,'received'),kind:'tool_result',tool:'Bash',toolUseId:'cut',isError:false}]);
          progress.open('run-a');await flushProgress();assert.equal(find('.progress-execution-command'),null);
          assert.equal(find('.progress-record-text').textContent,raw);assert.equal(host.querySelector('script'),null);assert.ok(find('.progress-truncated'));
          assert.equal(find('.progress-execution-output').textContent,'received');
        })()""")

    def test_existing_detailed_log_loads_before_showing_older_saved_command_fields(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'guard',runId:'run-a',tool:'Bash',command:'echo RAW_SECRET',output:'RAW_SECRET',state:'completed'}];
          let reply;api=()=>new Promise(resolve=>reply=resolve);progress.reset('A',meta(2),'run-a');progress.open('run-a');
          assert.equal(find('.progress-command-record'),null);assert.match(find('.progress-state').textContent,/불러오고/);
          reply(page([{...record(1,'{"command":"echo [redacted]"}'),kind:'tool_input',tool:'Bash',toolUseId:'guard'},
            {...record(2,'[redacted]'),kind:'tool_result',tool:'Bash',toolUseId:'guard',isError:false}]));await flushProgress();
          assert.equal(find('.progress-execution-command').textContent,'echo [redacted]');assert.equal(find('.progress-execution-output').textContent,'[redacted]');
        })()""")

    def test_closed_call_details_build_text_only_once_on_first_open(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'echo details',extra:'x'.repeat(6000)});
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'lazy'},
            {...record(2,'done'),kind:'tool_result',tool:'Bash',toolUseId:'lazy',isError:false}]);
          progress.open('run-a');await flushProgress();const details=find('.progress-call-details');
          assert.equal(details.children.length,1);assert.equal(details.querySelector('pre'),null);assert.equal(details.querySelector('button'),null);
          details.open=true;details.ontoggle();const text=details.querySelector('pre'),toggle=details.querySelector('button');
          assert.equal(text.textContent,raw.slice(0,1400));assert.ok(toggle);toggle.onclick();assert.equal(text.textContent,raw);
          details.open=false;details.ontoggle();details.open=true;details.ontoggle();
          assert.equal(details.querySelector('pre'),text);assert.equal(details.querySelector('button'),toggle);assert.equal(text.textContent,raw);
        })()""")

    def test_older_page_reuses_unchanged_pair_without_serializing_its_long_output_again(self):
        self.run_case(r"""(async()=>{
          const input={...record(10,'{"command":"echo long"}'),kind:'tool_input',tool:'Bash',toolUseId:'cached'},
            result={...record(11,'x'.repeat(60000)),kind:'tool_result',tool:'Bash',toolUseId:'cached',isError:false};
          api=async(path)=>path.includes('before=10')?page([record(1,'older')],false,{progress:meta(12)}):page([input,result,record(12)],true,{nextBefore:10,progress:meta(12)});
          progress.open('run-a');await flushProgress();const card=find('.progress-command-record'),original=JSON.stringify;let signatures=0;
          JSON.stringify=(value,...args)=>{if(Array.isArray(value)&&value[0]==='command')signatures++;return original(value,...args);};
          button('이전 기록 50개 보기').onclick();await flushProgress();JSON.stringify=original;
          assert.equal(signatures,0);assert.equal(find('.progress-command-record'),card);assert.equal(find('.progress-records').children.length,3);
        })()""")

    def test_closed_lazy_call_keeps_long_input_expansion_through_multiple_result_updates(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'echo preserve',extra:'x'.repeat(6000)});let revision=1;
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'retained'},
            {...record(2,'result '+revision),kind:'tool_result',tool:'Bash',toolUseId:'retained',isError:false}],false,{progress:meta(2,2,revision)});
          progress.open('run-a');await flushProgress();let details=find('.progress-call-details');details.open=true;details.ontoggle();
          details.querySelector('button').onclick();assert.equal(details.querySelector('pre').textContent,raw);details.open=false;details.ontoggle();
          for(revision=2;revision<=3;revision++){progress.metadata(meta(2,2,revision));await runProgressTimer();details=find('.progress-call-details');assert.equal(details.open,false);assert.equal(details.querySelector('pre'),null);}
          details.open=true;details.ontoggle();assert.equal(details.querySelector('pre').textContent,raw);assert.equal(details.querySelector('button').textContent,'내용 접기');
          // Once populated, the user's new collapsed choice overrides the remembered value.
          details.querySelector('button').onclick();details.open=false;details.ontoggle();revision=4;progress.metadata(meta(2,2,revision));await runProgressTimer();
          details=find('.progress-call-details');details.open=true;details.ontoggle();assert.equal(details.querySelector('pre').textContent,raw.slice(0,1400));assert.equal(details.querySelector('button').textContent,'내용 더 보기');
        })()""")

    def test_module_loads_before_app_and_old_short_activity_list_is_removed(self):
        markup = (ROOT / "local_app/web/index.html").read_text(encoding="utf-8")
        self.assertLess(markup.index('src="/progress-view.js"'), markup.index('src="/app.js"'))
        self.assertEqual(1, markup.count('id="progress-view"'))
        self.assertNotIn('id="activity"', markup)


if __name__ == "__main__":
    unittest.main()
