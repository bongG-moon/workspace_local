"""Lazy progress history follows the selected request without touching execution."""
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE, ROOT
from tests.test_workspace_request_timing_frontend import DOM_SUPPORT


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
            "context.document.createElementNS=(_,tag)=>new Element(tag);"
            "vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'progress-view.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'tool-activity.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[6],'utf8'),context,{filename:'execution-view.js'});"
            "vm.runInContext(fs.readFileSync(process.argv[7],'utf8'),context,{filename:'request-timing.js'});",
        )
        harness = harness.replace("const nodes=new Map();", DOM_SUPPORT.split("context.document.createElementNS")[0] + "const nodes=new Map();")
        setup = r"""
          active={id:'A',state:'running',workspace:'C:/task',messages:[],lastRunId:'run-a'};
          const progress=WorkspaceProgressView,allHost=$('progress-view');
          let host=allHost,detail=host.querySelector('details');
          const requestHosts=new Map();
          const selectScope=run=>{host=run?requestHosts.get(run):allHost;detail=host.querySelector('details');};
          const mountScope=run=>{if(!requestHosts.has(run)){const target=el('section');$('conversation').append(target);requestHosts.set(run,target);}progress.mountRequest(run,requestHosts.get(run));};
          const openScope=run=>{if(run)mountScope(run);selectScope(run);return progress.open(run);};
          const meta=(count,lastSeq=count,revision=count)=>({count,lastSeq,revision,available:count>0,truncated:false});
          const record=(seq,text='actual report '+seq,runId='run-a')=>({seq,runId,time:1700000000,kind:'assistant',title:'실제 설명',text});
          const page=(records,more=false,extra={})=>({records,hasMore:more,nextBefore:more?records[0].seq:null,progress:meta(records.at(-1)?.seq||0),...extra});
          const find=selector=>host.querySelector(selector);
          const buttons=()=>{const result=[];const visit=node=>{if(node.tagName==='BUTTON')result.push(node);for(const child of node.children||[])visit(child);};visit(host);return result;};
          const button=label=>{const result=buttons().find(node=>node.textContent===label);assert.ok(result,'Missing button '+label);return result;};
          const textOf=node=>[node?.textContent||'',...(node?.children||[]).map(textOf)].join(' ');
          const rawText=seq=>find('.progress-records').children.find(row=>row.dataset.seq===String(seq))?.querySelector('.progress-raw-text')?.textContent;
          const assertSummaryOnly=()=>{assert.equal(find('.progress-records').querySelector('pre'),null);assert.equal(find('.progress-call-details'),null);assert.equal(find('.progress-text-toggle'),null);};
          const calls=[];api=async(path,data,signal)=>{calls.push({path,data,signal});return page([]);};
          progress.reset('A',meta(0),'run-a');
          WorkspaceExecutionView.reset('A');WorkspaceRequestTiming.reset('A');
        """
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), setup + javascript,
             str(ROOT / "local_app/web/progress-view.js"), str(ROOT / "local_app/web/tool-activity.js"),
             str(ROOT / "local_app/web/execution-view.js"), str(ROOT / "local_app/web/request-timing.js")],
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
          detail.open=false;detail.ontoggle();assert.equal(label.textContent,'펼치기');assert.equal(find('.progress-body').children.length,0);
          openScope('run-a');await flushProgress();
          const requestSummary=find('.progress-summary'),requestLabel=find('.disclosure-action');
          const requestIcon=requestLabel.querySelector('svg');assert.ok(requestIcon);assert.equal(requestLabel.getAttribute('aria-hidden'),'true');assert.equal(requestSummary.getAttribute('aria-label'),'이번 요청 기록 접기');
          assert.equal(label.textContent,'펼치기');
          progress.metadata(meta(20));assert.equal(requestLabel.querySelector('svg'),requestIcon);assert.equal(detail.open,true);
          progress.close();assert.equal(requestLabel.querySelector('svg'),requestIcon);assert.equal(detail.open,false);assert.equal(requestSummary.getAttribute('aria-label'),'이번 요청 기록 펼치기');assert.equal(progressTimers.size,0);
          openScope('run-b');await flushProgress();const previousDetail=detail;progress.reset('B',meta(0),'run-b');
          assert.equal(previousDetail.open,false);assert.equal(host.children.length,0);selectScope();
          assert.equal(find('.progress-title').textContent,'전체 기록');assert.equal(find('.progress-body').children.length,0);
        })()""")

    def test_request_readers_open_in_place_without_opening_or_scrolling_all_history(self):
        self.run_case(r"""(async()=>{
          const area=$('work-area');area.clientHeight=600;area.scrollTop=40;area.getBoundingClientRect=()=>({top:0,bottom:600});
          allHost.getBoundingClientRect=()=>({top:1800,bottom:1900});
          mountScope('run-a');mountScope('run-b');
          const a=requestHosts.get('run-a'),b=requestHosts.get('run-b');
          a.getBoundingClientRect=()=>({top:100,bottom:350});b.getBoundingClientRect=()=>({top:360,bottom:580});
          api=async(path,data,signal)=>{calls.push({path,data,signal});const run=new URLSearchParams(path.split('?')[1]).get('runId');return page([record(run==='run-a'?1:2,'기록 '+run+' 입니다.',run)]);};
          assert.equal(calls.length,0);assert.equal(progress.open('missing'),false);assert.equal(calls.length,0);
          assert.equal(progress.open('run-a'),true);await flushProgress();assert.equal(progress.open('run-b'),true);await flushProgress();
          assert.equal(a.querySelector('details').open,true);assert.equal(b.querySelector('details').open,true);
          assert.equal(a.querySelector('.progress-record-summary').textContent,'기록 run-a 입니다.');assert.equal(b.querySelector('.progress-record-summary').textContent,'기록 run-b 입니다.');
          assert.notEqual(allHost.querySelector('details').open,true);assert.equal(allHost.querySelector('.progress-body').children.length,0);
          assert.equal(area.scrollTop,40);assert.equal(calls.length,2);assert.ok(calls.every(call=>call.data===undefined));
        })()""")

    def test_same_session_refresh_remounts_open_reader_and_keeps_raw_scroll_and_read_position(self):
        self.run_case(r"""(async()=>{
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([record(1,'long '.repeat(1000))]);};
          openScope('run-a');await flushProgress();button('원문 출력').onclick();
          const oldDetail=detail,oldScroll=find('.progress-scroll'),oldRecord=find('.progress-record');
          oldScroll.scrollHeight=3000;oldScroll.clientHeight=200;oldScroll.scrollTop=117;
          progress.reset('A',meta(2),'run-a');progress.preserveReadingPositions();
          const replacement=el('section');$('conversation').replaceChildren(replacement);
          oldScroll.scrollTop=0; // Real browser scroll boxes reset after detachment.
          progress.syncRequests([{runId:'run-a',host:replacement}]);
          assert.equal(replacement.querySelector('details'),oldDetail);assert.equal(oldDetail.open,true);
          assert.equal(replacement.querySelector('.progress-scroll'),oldScroll);assert.equal(oldScroll.scrollTop,117);
          assert.equal(replacement.querySelector('.progress-record'),oldRecord);assert.equal(oldRecord.querySelector('.progress-record-text').textContent,'long '.repeat(1000));
          await runProgressTimer();assert.equal(calls.length,1);assert.equal(oldScroll.scrollTop,117);
          assert.equal(replacement.querySelector('.progress-toolbar').children.find(node=>node.textContent==='새 기록 보기').hidden,false);
          assert.equal(allHost.hidden,false);assert.equal(allHost.querySelector('.progress-title').textContent,'전체 기록');
        })()""")

    def test_actual_session_recovery_and_restart_capture_scroll_before_detaching_and_do_not_cross_sessions(self):
        self.run_case(r"""(async()=>{
          refreshInspector=()=>{};poll=()=>{};WorkspaceToolActivity.reset('A');
          const snapshot={id:'A',state:'done',workspace:'C:/task',lastRunId:'run-a',seq:9,requests:[],executions:[],toolActivity:[],progress:meta(1),
            messages:[{role:'user',text:'question',runId:'run-a'},{role:'assistant',text:'answer',runId:'run-a'}]};
          Object.assign(active,snapshot);restoreSavedMessages(snapshot.messages);
          let replySession=snapshot;
          api=async(path)=>path.startsWith('/api/progress')?page([record(1,active.id+' retained record.')]):replySession;
          progress.open('run-a');await flushProgress();
          const conversation=$('conversation'),first=conversation.children.find(n=>n.classList.contains('request-record-slot'));
          const reader=first.querySelector('details'),scroller=first.querySelector('.progress-scroll');scroller.scrollHeight=3000;scroller.clientHeight=200;
          const replace=conversation.replaceChildren;
          conversation.replaceChildren=function(...args){
            const scrolls=this.children.map(node=>node.querySelector?.('.progress-scroll')).filter(Boolean);
            const result=replace.apply(this,args);for(const node of scrolls)node.scrollTop=0;return result;
          };
          for(const [top,restore]of [[90,()=>selectSession('A')],[117,()=>restoreEventSnapshot({...snapshot,seq:10},'A')],[173,()=>applyRestartSession({...snapshot,seq:11})]]){
            scroller.scrollTop=top;await restore();
            const target=conversation.children.find(n=>n.classList.contains('request-record-slot'));
            assert.equal(target.querySelector('details'),reader);assert.equal(reader.open,true);assert.equal(scroller.scrollTop,top);
          }
          // The same run identifier in a different session must get fresh state.
          replySession={...snapshot,id:'B',workspace:'C:/B'};await selectSession('B');
          const next=conversation.children.find(n=>n.classList.contains('request-record-slot'));
          assert.notEqual(next.querySelector('details'),reader);assert.notEqual(next.querySelector('details').open,true);
          progress.open('run-a');await flushProgress();
          assert.equal(next.querySelector('.progress-record-summary').textContent,'B retained record.');
          assert.notEqual(next.querySelector('.progress-scroll').scrollTop,173);assert.equal(reader.open,false);
        })()""")

    def test_sync_pruning_aborts_only_removed_request_and_ignores_its_late_reply(self):
        self.run_case(r"""(async()=>{
          const replies=[];api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise(resolve=>replies.push(resolve));};
          openScope('run-a');const a=host;openScope('run-b');const b=host;
          progress.syncRequests([{runId:'run-b',host:b}]);
          assert.equal(calls[0].signal.aborted,true);assert.equal(calls[1].signal.aborted,false);
          assert.equal(progress.open('run-a'),false);assert.equal(a.children.length,0);
          replies[0](page([record(1,'removed')]));replies[1](page([record(2,'보존한 기록입니다.','run-b')]));await flushProgress();
          assert.equal(a.children.length,0);assert.equal(b.querySelector('.progress-record-summary').textContent,'보존한 기록입니다.');
          assert.equal(allHost.hidden,false);assert.equal(allHost.querySelector('.progress-body').children.length,0);
        })()""")

    def test_raw_mode_shows_all_kinds_full_literal_text_and_keeps_readable_tool_labels(self):
        self.run_case(r"""(async()=>{
          const raw='{\n  "command": "Get-ChildItem",\n  "timeout": 1500,\n  "duration_ms": 33\n}';
          const report='```powershell\n<script>literal</script>\n```\n'+'long explanation '.repeat(300);
          const rows=[record(1,report),{...record(2,'{"path":"file.csv"}'),kind:'tool_input',tool:'Read',toolUseId:'read'},
            {...record(3,'{"skill":"company:report"}'),kind:'tool_input',tool:'Skill',toolUseId:'skill'},
            {...record(4,raw),kind:'tool_input',tool:'PowerShell',toolUseId:'shell'},
            {...record(5,'<img src=x onerror=alert(1)>\nline 2'),kind:'tool_result',tool:'PowerShell',toolUseId:'shell',isError:false},
            {...record(6,'{"rows":[1,2]}'),kind:'tool_result',tool:'mcp__reports__read',toolUseId:'mcp'},
            {...record(7,'Waiting'),kind:'status'}, {...record(8,'Finished\nCLI 보고 소요 시간: 12400ms'),kind:'result',title:'CLI 결과'},
            {...record(9,'error\nsecond line'),kind:'error'}];
          const nonShell=rows.filter(row=>row.tool!=='PowerShell').map(row=>({...row,runId:'run-b'}));
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page(path.includes('runId=run-b')?nonShell:rows);};
          openScope('run-a');await flushProgress();
          const labels=find('.progress-records').children.map(row=>row.querySelector('.tool-name')?.textContent).filter(Boolean);
          assert.equal(labels.join('|'),'Read|Skill|PowerShell|mcp__reports__read');
          const skill=find('.progress-records').children.find(row=>row.querySelector('.tool-name')?.textContent==='Skill');
          assert.equal(skill.querySelector('.progress-tool').dataset.toolKind,'skill');assert.ok(skill.querySelector('.progress-tool').classList.contains('tool-identity'));
          assertSummaryOnly();assert.ok(find('.progress-record-summary').textContent.length<=180);
          const toggle=button('원문 출력');toggle.onclick();assert.equal(toggle.getAttribute('aria-pressed'),'true');
          assert.equal(find('.progress-filters').getAttribute('aria-label'),'기록 표시 방식');
          assert.equal(find('.progress-records').children.length,rows.length);
          find('.progress-records').children.forEach((item,index)=>{
            assert.equal(item.dataset.seq,String(rows[index].seq));assert.equal(item.dataset.kind,rows[index].kind);
            assert.ok(item.classList.contains('progress-raw-record'));assert.equal(item.querySelector('.progress-raw-text').textContent,rows[index].text);
          });
          assert.equal(find('.progress-text-toggle'),null);assert.equal(find('.progress-command-record'),null);
          assert.match(find('.progress-description').textContent,/모든 도구/);assert.match(find('.progress-note').textContent,/저장된 범위/);
          assert.equal(host.querySelector('script'),null);assert.equal(host.querySelector('img'),null);assert.equal(host.querySelector('textarea'),null);assert.equal(host.querySelector('input'),null);
          button('전체 내역').onclick();assert.equal(find('.progress-records').children.length,8);
          assert.match(textOf(find('.progress-records').children.find(row=>row.dataset.seq==='8')),/12\.4초/);assertSummaryOnly();
          assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);assert.equal(rows[3].text,raw);
          button('원문 출력').onclick();const a=host;
          openScope('run-b');await flushProgress();assert.equal(button('전체 내역').getAttribute('aria-pressed'),'true');
          button('원문 출력').onclick();assert.equal(find('.progress-records').children.length,nonShell.length);
          assert.equal(find('.progress-state').textContent,'');assert.equal(a.querySelector('.progress-filters').children[1].getAttribute('aria-pressed'),'true');
          openScope();await flushProgress();assert.equal(button('전체 내역').getAttribute('aria-pressed'),'true');
        })()""")

    def test_raw_shell_events_keep_interleaved_sequences_and_cross_page_companions_without_duplicates(self):
        self.run_case(r"""(async()=>{
          const shell=(seq,kind,text)=>({...record(seq,text),kind,tool:'Bash',toolUseId:'boundary'});
          const input=shell(10,'tool_input','{"command":"echo boundary","other":"keep"}');
          const result={...shell(61,'tool_result','output\nlast line'),isError:false};
          const repeat=shell(12,'tool_input','{"command":"second stored input"}');
          api=async(path)=>{calls.push({path});return path.includes('before=61')?page([input,record(11,'interleaved explanation'),repeat],false,{companions:[result]}):page([result,record(62,'after result')],true,{nextBefore:61,companions:[input]});};
          openScope('run-a');await flushProgress();button('원문 출력').onclick();
          const sequence=()=>find('.progress-records').children.map(row=>Number(row.dataset.seq));
          assert.equal(sequence().join(','),'10,61,62');
          button('이전 기록 50개 보기').onclick();await flushProgress();assert.match(calls[1].path,/before=61/);
          assert.equal(sequence().join(','),'10,11,12,61,62');assert.equal(new Set(sequence()).size,5);
          assert.equal(find('.progress-records').children[0].querySelector('pre').textContent,input.text);
          assert.equal(find('.progress-records').children[2].querySelector('pre').textContent,repeat.text);
          assert.equal(find('.progress-records').children[3].querySelector('pre').textContent,result.text);
          button('전체 내역').onclick();assert.equal(find('.progress-records').children.filter(row=>row.classList.contains('progress-command-record')).length,1);
          button('원문 출력').onclick();assert.equal(sequence().join(','),'10,11,12,61,62');assert.equal(calls.length,2);
          button('최신 내용 보기').onclick();await flushProgress();assert.equal(sequence().join(','),'10,61,62');
        })()""")

    def test_raw_mode_roundtrip_preserves_summary_dom_both_positions_and_same_session_reattach(self):
        self.run_case(r"""(async()=>{
          const text='자료를 확인하고 있습니다. '+ '추가 설명입니다. '.repeat(300);api=async()=>page([record(1,text)]);
          openScope('run-a');await flushProgress();assertSummaryOnly();
          const readable=find('.progress-record'),summary=readable.querySelector('.progress-record-summary').textContent,scroller=find('.progress-scroll');
          assert.ok(summary.length<=180);assert.match(summary,/자료를 확인/);scroller.scrollHeight=4000;scroller.clientHeight=200;scroller.scrollTop=90;
          button('원문 출력').onclick();const raw=find('.progress-record');assert.notEqual(raw,readable);assert.equal(raw.querySelector('pre').textContent,text);scroller.scrollTop=220;
          button('전체 내역').onclick();assert.equal(find('.progress-record'),readable);assert.equal(readable.querySelector('.progress-record-summary').textContent,summary);assert.equal(scroller.scrollTop,90);assertSummaryOnly();
          button('원문 출력').onclick();assert.equal(find('.progress-record'),raw);assert.equal(scroller.scrollTop,220);
          const oldDetail=detail;progress.reset('A',meta(2),'run-a');progress.preserveReadingPositions();
          const next=el('section');$('conversation').replaceChildren(next);scroller.scrollTop=0;
          progress.syncRequests([{runId:'run-a',host:next}]);host=next;detail=next.querySelector('details');
          assert.equal(detail,oldDetail);assert.equal(detail.open,true);assert.equal(scroller.scrollTop,220);assert.equal(button('원문 출력').getAttribute('aria-pressed'),'true');
          await runProgressTimer();assert.equal(find('.progress-record'),raw);assert.equal(scroller.scrollTop,220);assert.equal(button('새 기록 보기').hidden,false);
          button('전체 내역').onclick();assert.equal(find('.progress-record'),readable);assert.equal(scroller.scrollTop,90);
        })()""")

    def test_mode_return_keeps_the_read_record_when_other_mode_loads_an_older_page(self):
        self.run_case(r"""(async()=>{
          api=async(path)=>{calls.push({path});const older=path.includes('before=51');return page(Array.from({length:50},(_,i)=>record(i+(older?1:51))),!older);};
          openScope('run-a');await flushProgress();
          const scroller=find('.progress-scroll');scroller.scrollHeight=10000;scroller.clientHeight=200;scroller.scrollTop=300;
          const visible=()=>find('.progress-records').children.find(row=>row.getBoundingClientRect().bottom>0).dataset.seq;
          assert.equal(visible(),'54');button('원문 출력').onclick();scroller.scrollTop=400;assert.equal(visible(),'55');
          button('이전 기록 50개 보기').onclick();await flushProgress();assert.equal(scroller.scrollTop,5400);assert.equal(visible(),'55');
          button('전체 내역').onclick();assert.equal(scroller.scrollTop,5300);assert.equal(visible(),'54');
          button('원문 출력').onclick();assert.equal(scroller.scrollTop,5400);assert.equal(visible(),'55');
          assert.equal(calls.length,2);
        })()""")

    def test_raw_mode_bounds_fallbacks_are_source_marked_and_do_not_repeat_authoritative_payload(self):
        self.run_case(r"""(async()=>{
          active.state='done';active.executions=[
            {id:'partial',runId:'run-a',tool:'PowerShell',state:'completed',command:'saved command\nline 2',output:'STALE output'},
            {id:'complete',runId:'run-a',tool:'Bash',state:'completed',command:'STALE command',output:'STALE complete'},
            {id:'other',runId:'run-b',tool:'Bash',state:'completed',command:'FOREIGN command',output:'FOREIGN output'}];
          active.toolActivity=[{id:'old-read',runId:'run-a',tool:'Read',action:'자료 읽기',target:'legacy.csv',state:'completed'}];
          const shell=(seq,id,kind,text,tool='Bash')=>({...record(seq,text),kind,tool,toolUseId:id});
          const rows=[shell(1,'partial','tool_result','authoritative result','PowerShell'),shell(2,'complete','tool_input','{"command":"authoritative command"}'),shell(3,'complete','tool_result','authoritative complete'),record(4,'z'.repeat(66000))];
          api=async()=>page(rows);openScope('run-a');await flushProgress();button('원문 출력').onclick();
          const list=find('.progress-records'),saved=list.children.filter(row=>row.classList.contains('progress-saved-record'));
          assert.equal(saved.length,1);assert.equal(saved[0].dataset.seq,undefined);assert.equal(saved[0].dataset.source,'saved_execution');
          assert.equal(saved[0].querySelector('pre').textContent,'saved command\nline 2');assert.match(saved[0].querySelector('.progress-source-note').textContent,/개별 시점은 확인할 수 없습니다/);
          const texts=node=>[node.textContent||'',...(node.children||[]).map(texts)].join(' ');
          assert.doesNotMatch(texts(list),/STALE|FOREIGN/);assert.equal(list.children.length,6);
          assert.match(find('.progress-legacy-record').querySelector('.progress-source-note').textContent,/원문은 포함되지/);
          const long=list.children.find(row=>row.dataset.seq==='4');assert.equal(long.querySelector('pre').textContent.length,65536);assert.ok(long.querySelector('.progress-truncated'));
          assert.equal(find('.progress-text-toggle'),null);
        })()""")

    def test_literal_reports_are_lazy_filtered_summary_is_short_and_raw_stays_complete(self):
        self.run_case(r"""(async()=>{
          const danger='<img src=x onerror=alert(1)>',text=danger+'x'.repeat(60000);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([{...record(1,text),kind:'tool_result',tool:'Read',parentToolUseId:'agent-1',truncated:true}]);};
          openScope('run-a');await flushProgress();assertSummaryOnly();
          assert.equal(calls.length,1);assert.match(calls[0].path,/limit=50&runId=run-a/);assert.equal(calls[0].data,undefined);
          assert.equal(find('.progress-records').children.length,1);assert.doesNotMatch(textOf(find('.progress-records')),/onerror|xxxx/);
          assert.equal(find('.progress-child').textContent,'추가 작업자의 보고');assert.equal(find('.progress-tool').querySelector('.tool-name').textContent,'Read');
          button('원문 출력').onclick();assert.equal(rawText(1),text);assert.equal(host.querySelector('img'),null);assert.equal(find('.progress-raw-text').children.length,0);
          progress.close();assert.equal(find('.progress-body').children.length,0);assert.equal(detail.open,false);
          progress.metadata(meta(2));assert.equal(progressTimers.size,0);assert.equal(calls.length,1);
        })()""")

    def test_old_cli_summary_duration_displays_seconds_without_changing_record_or_tool_text(self):
        self.run_case(r"""(async()=>{
          const original='Finished\nCLI 보고 소요 시간: 1500ms';
          const rows=[{...record(1,original),kind:'result',title:'CLI 결과'},
            {...record(2,'CLI 보고 소요 시간: 10ms'),kind:'error',title:'CLI 오류'},
            {...record(3,original),kind:'tool_result',title:'Read 결과',tool:'Read'},
            {...record(4,'{"timeout":1500,"duration_ms":10}'),kind:'tool_input',tool:'Read'},
            {...record(5,'CLI 보고 소요 시간: -1ms'),kind:'result',title:'CLI 결과'},
            {...record(6,'CLI 보고 소요 시간: 1000000000000ms'),kind:'result',title:'CLI 결과'}];
          api=async()=>page(rows);openScope('run-a');await flushProgress();assertSummaryOnly();
          const content=[...find('.progress-records').children].map(item=>textOf(item));
          assert.match(content[0],/1\.5초/);assert.match(content[1],/0\.01초/);assert.doesNotMatch(content[0]+content[1],/1500ms|10ms/);
          assert.doesNotMatch(content[3],/timeout|duration_ms|1500/);
          button('원문 출력').onclick();rows.forEach(row=>assert.equal(rawText(row.seq),row.text));assert.equal(rows[0].text,original);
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
          openScope('run-a');await flushProgress();
          const detailed=find('.progress-records').children.filter(node=>!node.classList.contains('progress-legacy-record'));
          detailed.forEach((item,index)=>{
            const label=item.querySelector('.progress-tool');
            assert.equal(label.dataset.toolKind,expected[index]);
            assert.equal(label.querySelector('.tool-category-label').textContent,labels[index]);
            assert.equal(label.querySelector('.tool-name').textContent,names[index]);
          });
          assertSummaryOnly();button('원문 출력').onclick();const input=find('.progress-raw-text');
          assert.equal(input.textContent,raw);assert.equal(input.dataset.toolKind,undefined);assert.equal(input.children.length,0);
          assert.equal(host.querySelector('img'),null);assert.match(calls[0].path,/runId=run-a/);
          openScope('old-run');await flushProgress();
          const old=find('.progress-records').children.filter(node=>node.classList.contains('progress-legacy-record'));assert.equal(old.length,3);
          old.forEach((item,index)=>{
            const label=item.querySelector('.progress-tool');
            assert.equal(label.dataset.toolKind,expected[index]);assert.equal(label.querySelector('.tool-name').textContent,names[index]);
          });
          assert.match(textOf(old[0]),/company:report/);assertSummaryOnly();

          assert.equal(old[0].querySelector('.progress-state-label').textContent,'결과 수신');
          assert.equal(calls.length,2);assert.match(calls[1].path,/runId=old-run/);assert.ok(calls.every(call=>call.data===undefined));
          progress.close();progress.metadata(meta(4));assert.equal(calls.length,2);assert.equal(progressTimers.size,0);
        })()""")

    def test_request_footer_follows_each_last_answer_and_keeps_time_in_its_summary(self):
        self.run_case(r"""(async()=>{
          const finished=(id,ms)=>({runId:id,status:'done',durationMs:ms,startedAt:100,finishedAt:100+ms/1000});
          const messages=[{role:'user',text:'first question',runId:'run-a',runTiming:finished('run-a',4000)},
            {role:'assistant',text:'first progress',runId:'run-a'},{role:'assistant',text:'first answer',runId:'run-a'},
            {role:'user',text:'second question',runId:'run-b',runTiming:finished('run-b',2000)},
            {role:'assistant',text:'second answer',runId:'run-b'}];
          active.state='done';active.lastRunId='run-b';active.messages=messages;restoreSavedMessages(messages);
          WorkspaceRequestTiming.restore(messages);syncRequestRecords();
          const nodes=[...$('conversation').children],reader=id=>nodes.find(n=>n.classList.contains('request-record-slot')&&n.dataset.runId===id);
          for(const id of ['run-a','run-b']){
            const response=nodes.filter(n=>n.classList.contains('assistant')&&n.dataset.runId===id).at(-1),panel=reader(id);
            assert.equal(response.nextSibling,panel);assert.equal(panel.querySelector('.progress-title').textContent,'이번 요청 기록');
            assert.equal(panel.querySelector('.progress-count').hidden,true);assert.equal(panel.querySelector('.progress-count').textContent,'');
            assert.ok(panel.querySelector('.request-metadata').contains(panel.querySelector('.request-timing')));
            assert.ok(panel.querySelector('.disclosure-action').querySelector('svg'));assert.notEqual(panel.querySelector('details').open,true);
          }
          const secondQuestion=nodes.find(n=>n.classList.contains('user')&&n.dataset.runId==='run-b');
          assert.equal(reader('run-a').nextSibling,secondQuestion);assert.equal(nodes.filter(n=>n.classList.contains('request-timing')).length,0);
          assert.match(textOf(reader('run-a').querySelector('.request-metadata')),/4초 소요/);assert.equal(calls.length,0);
        })()""")

    def test_request_footer_keeps_open_raw_reader_through_late_answer_and_terminal_refresh(self):
        self.run_case(r"""(async()=>{
          active.messages=[{role:'user',text:'question',runId:'run-a'}];restoreSavedMessages(active.messages);
          api=async()=>page([record(1,'raw evidence')]);progress.open('run-a');await flushProgress();
          const conversation=$('conversation'),panel=conversation.children.find(n=>n.classList.contains('request-record-slot'));
          const rawButton=panel.querySelectorAll('button').find(node=>node.textContent==='원문 출력');rawButton.onclick();rawButton.focus();
          const reader=panel.querySelector('details'),scroller=panel.querySelector('.progress-scroll');scroller.scrollHeight=2000;scroller.clientHeight=200;scroller.scrollTop=117;
          renderMessage({role:'assistant',text:'late answer',runId:'run-a'});
          WorkspaceRequestTiming.render({runId:'run-a',status:'done',durationMs:4000,startedAt:100,finishedAt:104});
          const response=conversation.children.filter(n=>n.classList.contains('assistant')).at(-1);assert.equal(response.nextSibling,panel);
          assert.equal(panel.querySelector('details'),reader);assert.equal(reader.open,true);assert.equal(scroller.scrollTop,117);assert.equal(document.activeElement,rawButton);
          const insert=conversation.insertBefore;let moves=0;conversation.insertBefore=function(...args){moves++;return insert.apply(this,args);};
          for(let i=0;i<25;i++){syncRequestRecords();WorkspaceRequestTiming.sync('run-a');progress.activityChanged();}
          assert.equal(moves,0);assert.equal(panel.querySelector('.progress-raw-text').textContent,'raw evidence');assert.equal(scroller.scrollTop,117);
          assert.equal(panel.querySelector('.request-metadata').querySelectorAll('.request-timing').length,1);
        })()""")

    def test_live_metadata_waits_for_real_duration_and_reuses_its_time_node(self):
        self.run_case(r"""
          renderMessage({role:'user',text:'question',runId:'run-a'});
          const panel=$('conversation').children.find(n=>n.classList.contains('request-record-slot'));
          const metadata=panel.querySelector('.request-metadata'),live=metadata.querySelector('.request-timing');
          assert.match(textOf(metadata),/응답 중/);assert.doesNotMatch(textOf(metadata),/소요/);assert.equal(live.dataset.completed,'false');
          assert.equal(live.querySelector('.icon').getAttribute('hidden'),'');
          setStatus('approval');assert.equal(metadata.querySelector('.request-timing'),live);assert.match(textOf(metadata),/승인 대기/);
          setStatus('done');assert.equal(metadata.hidden,false);assert.equal(metadata.querySelector('.request-timing'),live);assert.match(textOf(metadata),/응답 완료/);assert.doesNotMatch(textOf(metadata),/소요/);assert.equal(live.querySelector('.icon').getAttribute('hidden'),'');
          WorkspaceRequestTiming.render({runId:'run-a',status:'done',durationMs:4000,startedAt:100,finishedAt:104});
          assert.equal(metadata.hidden,false);assert.equal(metadata.querySelector('.request-timing'),live);assert.equal(live.dataset.completed,'true');
          assert.match(textOf(metadata),/4초 소요/);assert.equal(live.querySelector('.icon').getAttribute('hidden'),null);
        """)

    def test_request_and_all_record_titles_keep_independent_scopes(self):
        self.run_case(r"""(async()=>{
          const allSummary=find('.progress-summary'),allTitle=find('.progress-title');
          assert.equal(allTitle.textContent,'전체 기록');mountScope('run-a');
          openScope('old-run');await flushProgress();
          const oldDetail=detail,oldTitle=find('.progress-title');
          assert.equal(oldTitle.textContent,'이번 요청 기록');assert.equal(find('.progress-summary').getAttribute('aria-label'),'이번 요청 기록 접기');
          assert.equal(allTitle.textContent,'전체 기록');assert.match(calls.at(-1).path,/runId=old-run/);
          button('전체 기록').onclick();await flushProgress();selectScope();
          assert.equal(oldDetail.open,true);assert.equal(oldTitle.textContent,'이번 요청 기록');
          assert.equal(allSummary.getAttribute('aria-label'),'업무 전체 기록 접기');
          assert.ok(!calls.at(-1).path.includes('runId='));assert.equal(find('.progress-scope').textContent,'이 업무의 전체 기록');
          button('이번 요청').onclick();await flushProgress();selectScope('run-a');
          assert.equal(find('.progress-title').textContent,'이번 요청 기록');assert.equal(find('.progress-summary').getAttribute('aria-label'),'이번 요청 기록 접기');
          assert.match(calls.at(-1).path,/runId=run-a/);progress.close();
          assert.equal(allTitle.textContent,'전체 기록');assert.equal(allSummary.getAttribute('aria-label'),'업무 전체 기록 펼치기');
          progress.reset('B',meta(0),'run-b');selectScope();assert.equal(allHost.hidden,false);
          assert.equal(calls.length,3);assert.equal(progressTimers.size,0);
        })()""")

    def test_revision_updates_same_raw_record_without_losing_mode_or_toolbar_focus(self):
        self.run_case(r"""(async()=>{
          let text='a'.repeat(2000),revision=1;api=async()=>page([record(1,text)],false,{progress:meta(1,1,revision)});
          openScope();await flushProgress();button('원문 출력').onclick();button('원문 출력').focus();
          text+='new actual progress';revision=2;progress.metadata(meta(1,1,2));await runProgressTimer();
          assert.equal(rawText(1),text);assert.equal(find('.progress-records').children.length,1);
          assert.equal(document.activeElement,button('원문 출력'));assert.equal(button('원문 출력').getAttribute('aria-pressed'),'true');
          button('전체 내역').onclick();assertSummaryOnly();assert.ok(find('.progress-record-summary').textContent.length<=180);
        })()""")

    def test_metadata_bursts_and_inflight_changes_use_one_followup_request(self):
        self.run_case(r"""(async()=>{
          let reply;api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise(resolve=>reply=resolve);};
          openScope();for(let i=1;i<=20;i++)progress.metadata(meta(i));
          assert.equal(calls.length,1);assert.equal(progressTimers.size,0);
          reply(page([record(1)],false,{progress:meta(1)}));await flushProgress();
          assert.equal(find('.progress-count').textContent,'20개 기록');assert.equal(progressTimers.size,1);
          await runProgressTimer();assert.equal(calls.length,2);
          reply(page([record(20)],false,{progress:meta(20)}));await flushProgress();assert.equal(progressTimers.size,0);
          for(let i=21;i<=40;i++)progress.metadata(meta(i));assert.equal(progressTimers.size,1);
          progress.close();assert.equal(progressTimers.size,0);
        })()""")

    def test_independent_requests_keep_inflight_reads_and_session_change_rejects_stale_responses(self):
        self.run_case(r"""(async()=>{
          const replies=[];api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise(resolve=>replies.push(resolve));};
          openScope('run-a');const hostA=host;openScope('run-b');const hostB=host;
          assert.equal(calls[0].signal.aborted,false);assert.equal(calls[1].signal.aborted,false);
          replies[1](page([record(2,'올바른 요청입니다.','run-b')]));await flushProgress();
          assert.equal(hostB.querySelector('.progress-record-summary').textContent,'올바른 요청입니다.');
          assert.equal(hostA.querySelector('.progress-records').children.length,0);
          progress.reset('B',meta(0),'run-b');assert.equal(calls[0].signal.aborted,true);
          replies[0](page([record(1,'wrong session')]));await flushProgress();
          assert.equal(hostA.children.length,0);assert.equal(hostB.children.length,0);assert.equal(allHost.hidden,false);
          openScope('run-b');replies[2](page([record(3,'새 업무의 기록입니다.','run-b')]));await flushProgress();
          assert.equal(find('.progress-record-summary').textContent,'새 업무의 기록입니다.');
          progress.reset();assert.equal(host.hidden,true);assert.equal(allHost.hidden,true);
        })()""")

    def test_scrolling_away_during_request_keeps_reading_position(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([record(1)]);openScope();await flushProgress();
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
          openScope();await flushProgress();const scroller=find('.progress-scroll');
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
          openScope();await flushProgress();assert.equal(find('.progress-note').textContent,'이전 버전에서 수행한 상세 기록은 없습니다.');assert.equal(find('.progress-state').textContent,'');
          progress.close();api=async()=>{throw Error('연결 확인 필요');};openScope();await flushProgress();
          assert.equal(find('.progress-state').textContent,'연결 확인 필요');assert.equal(button('다시 확인').hidden,false);
          assert.equal(progressTimers.size,0);api=async()=>page([record(1)]);button('다시 확인').onclick();await flushProgress();
          assert.equal(find('.progress-records').children.length,1);
        })()""")

    def test_old_tool_summary_is_preserved_when_a_mixed_session_has_no_run_log(self):
        self.run_case(r"""(async()=>{
          active.toolActivity=[{id:'old',runId:'old-run',tool:'Read',action:'자료 읽기',target:'old.csv',state:'completed'},
            {id:'new',runId:'run-a',tool:'Bash',action:'확인',target:'new task',state:'running'}];
          api=async(path)=>path.includes('runId=old-run')?page([],false,{progress:meta(3),notice:'이 요청은 상세 기록이 없습니다.'}):page([record(3,'새 실제 결과입니다.')]);
          progress.reset('A',meta(3),'run-a');openScope('old-run');await flushProgress();
          const legacy=find('.progress-legacy-record');assert.match(legacy.querySelector('.progress-source-note').textContent,/이전 버전/);
          assert.match(legacy.querySelector('.progress-record-summary').textContent,/old.csv/);assert.equal(find('.progress-records').children.length,1);
          openScope('run-a');await flushProgress();assert.equal(find('.progress-legacy'),null);
          assert.equal(find('.progress-record-summary').textContent,'새 실제 결과입니다.');
        })()""")

    def test_explicit_open_reveals_only_inside_work_area_without_outer_page_scroll(self):
        self.run_case(r"""(async()=>{
          host.scrollIntoView=()=>{throw Error('Outer document must not scroll');};
          const area=$('work-area');area.scrollHeight=1500;area.clientHeight=200;area.scrollTop=0;
          area.getBoundingClientRect=()=>({top:40,bottom:240});let panelHeight=100;
          host.getBoundingClientRect=()=>({top:340-area.scrollTop,bottom:340+panelHeight-area.scrollTop});
          let focusOptions;detail.querySelector('summary').focus=options=>{focusOptions=options;};
          let reply;api=()=>new Promise(resolve=>reply=resolve);openScope();
          assert.equal(area.scrollTop,200);assert.equal(focusOptions.preventScroll,true);
          panelHeight=160;reply(page([record(1)]));await flushProgress();assert.equal(area.scrollTop,260);
          area.scrollTop=7;progress.metadata(meta(2));api=async()=>page([record(2)]);await runProgressTimer();assert.equal(area.scrollTop,7);
          panelHeight=400;button('최신 내용 보기').onclick();await flushProgress();assert.equal(area.scrollTop,300);
        })()""")

    def test_existing_tool_openers_use_local_reader_and_footer_uses_all_records(self):
        self.run_case(r"""(async()=>{
          WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([]);renderMessage({role:'user',text:'request',runId:'run-a'});requestHosts.set('run-a',$('conversation').children.find(node=>node.classList.contains('request-record-slot')));
          WorkspaceToolActivity.render({id:'tool',runId:'run-a',tool:'Read',state:'running',action:'자료 읽기'});
          const card=$('conversation').querySelector('.tool-activity-card');
          card.querySelector('.tool-call-history').onclick();await flushProgress();selectScope('run-a');
          assert.match(calls[0].path,/runId=run-a/);assert.equal(detail.open,true);
          assert.notEqual(allHost.querySelector('details').open,true);
          $('progress-open').onclick();await flushProgress();selectScope();
          assert.ok(!calls.at(-1).path.includes('runId='));assert.equal(detail.open,true);
          assert.equal(requestHosts.get('run-a').querySelector('details').open,true);
          showHome();assert.equal(allHost.hidden,true);assert.equal(find('.progress-body').children.length,0);
        })()""")

    def test_catalog_blocks_programmatic_and_native_open_until_conversation_returns(self):
        self.run_case(r"""(async()=>{
          let catalog=true;globalThis.WorkspaceCapabilities={isOpen:()=>catalog};
          const area=$('work-area');area.scrollTop=43;area.clientHeight=100;
          mountScope('run-a');selectScope('run-a');host.getBoundingClientRect=()=>({top:400,bottom:500});$('capabilities-search').focus();
          assert.equal(openScope('run-a'),false);assert.equal(calls.length,0);
          detail.open=true;detail.ontoggle();await flushProgress();
          assert.equal(find('.progress-body').children.length,0);assert.equal(calls.length,0);
          progress.metadata(meta(8));assert.equal(progressTimers.size,0);
          assert.equal(area.scrollTop,43);assert.equal(document.activeElement,$('capabilities-search'));
          catalog=false;assert.equal(openScope('run-a'),true);await flushProgress();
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
          api=async()=>page([record(1)]);openScope();await flushProgress();
          assert.ok(frames.length>0,'The completed detail response must queue a reveal');
          catalog=true;area.scrollTop=37;$('capabilities-search').focus();
          for(const frame of frames)frame();
          assert.equal(area.scrollTop,37);assert.equal(document.activeElement,$('capabilities-search'));
          progress.close();assert.equal(find('.progress-body').children.length,0);
          assert.equal(progressTimers.size,0);
        })()""")

    def test_malformed_or_foreign_request_records_never_replace_valid_rows(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([record(1,'wrong','run-b')]);openScope('run-a');await flushProgress();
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
          WorkspaceExecutionView.reset('A');WorkspaceRequestTiming.reset('A');WorkspaceExecutionView.restore(active.executions,[]);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([],false,{progress:meta(3),notice:'이 요청은 상세 기록이 없습니다.'});};
          progress.reset('A',meta(3),'run-a');openScope('old-run');await flushProgress();assertSummaryOnly();
          assert.equal(find('.progress-executions'),null);assert.doesNotMatch(textOf(find('.progress-records')),/echo old|onerror|old command output|newer/);
          assert.match(textOf(find('.progress-legacy-record')),/old.csv/);
          button('원문 출력').onclick();let saved=find('.progress-saved-record');
          assert.equal(saved.children.filter(node=>node.tagName==='PRE').map(node=>node.textContent).join('|'),'echo old '+danger+'|old command output');assert.equal(host.querySelector('img'),null);
          assert.doesNotMatch(textOf(find('.progress-records')),/newer/);assert.equal(calls.length,1);assert.match(calls[0].path,/runId=old-run/);assert.equal(calls[0].data,undefined);
          openScope('run-a');await flushProgress();assertSummaryOnly();button('원문 출력').onclick();
          assert.match(textOf(find('.progress-saved-record')),/newer output/);assert.equal(find('.progress-legacy-record'),null);
        })()""")

    def test_live_execution_replacement_is_accessible_while_progress_read_waits_or_fails(self):
        self.run_case(r"""(async()=>{
          active.executions=[];WorkspaceExecutionView.reset('A');
          const command={id:'shell',runId:'run-a',tool:'Bash',state:'requested',command:'echo newly received'};
          handleEvent({type:'execution',data:command});handleEvent({type:'execution',data:{...command,state:'completed',output:'fresh output'}});
          let rejectRead;api=(path,data,signal)=>{calls.push({path,data,signal});return new Promise((resolve,reject)=>rejectRead=reject);};
          openScope('run-a');assertSummaryOnly();assert.equal(find('.progress-command-record').dataset.executionState,'completed');
          button('원문 출력').onclick();assert.match(textOf(find('.progress-saved-record')),/echo newly received/);assert.match(textOf(find('.progress-saved-record')),/fresh output/);
          rejectRead(Error('상세 기록 읽기 실패'));await flushProgress();assert.match(textOf(find('.progress-saved-record')),/fresh output/);
          assert.match(find('.progress-state').textContent,/상세 기록 읽기 실패/);assert.equal(button('다시 확인').hidden,false);assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
          active={id:'B',state:'done',messages:[],executions:[]};WorkspaceExecutionView.reset('B');progress.reset('B',meta(0),'run-b');assert.equal(host.children.length,0);
          api=async()=>page([]);openScope('run-b');await flushProgress();assert.equal(find('.progress-saved-record'),null);assert.equal(find('.progress-command-record'),null);
        })()""")

    def test_detailed_log_and_saved_command_use_one_timeline_without_a_supplement(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'shell',runId:'run-a',tool:'Bash',state:'completed',command:'echo retained',output:'retained output'}];
          WorkspaceExecutionView.reset('A');WorkspaceRequestTiming.reset('A');WorkspaceExecutionView.restore(active.executions,[]);
          api=async(path,data,signal)=>{calls.push({path,data,signal});return page([record(1,'자료를 확인했습니다.')]);};
          openScope('run-a');await flushProgress();assert.equal(find('.progress-records').children.length,2);assertSummaryOnly();
          assert.equal(find('.progress-executions'),null);assert.equal(find('.progress-execution-details'),null);assert.doesNotMatch(textOf(find('.progress-records')),/echo retained|retained output/);
          button('원문 출력').onclick();assert.equal(find('.progress-records').children.length,2);assert.equal(rawText(1),'자료를 확인했습니다.');
          assert.match(textOf(find('.progress-saved-record')),/echo retained/);assert.match(textOf(find('.progress-saved-record')),/retained output/);assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
        })()""")

    def test_completed_and_pruned_activity_never_hides_all_records_footer(self):
        self.run_case(r"""(async()=>{
          WorkspaceToolActivity.reset('A');WorkspaceToolActivity.restore([]);renderMessage({role:'user',text:'request',runId:'run-a'});requestHosts.set('run-a',$('conversation').children.find(node=>node.classList.contains('request-record-slot')));
          WorkspaceToolActivity.render({id:'tool',runId:'run-a',tool:'Read',state:'completed',action:'자료 읽기'});
          assert.equal(allHost.hidden,false);setStatus('done');assert.equal(allHost.hidden,false);
          assert.equal(calls.length,0);assert.equal(progressTimers.size,0);
          const card=$('conversation').querySelector('.tool-activity-card');
          card.querySelector('.tool-call-history').onclick();await flushProgress();selectScope('run-a');
          assert.equal(detail.open,true);assert.match(calls.at(-1).path,/runId=run-a/);assert.equal(allHost.hidden,false);
          progress.close();assert.equal(allHost.hidden,false);
          $('progress-open').onclick();await flushProgress();selectScope();
          assert.equal(detail.open,true);assert.ok(!calls.at(-1).path.includes('runId='));
          progress.close();card.remove();progress.currentRun('run-a');assert.equal(allHost.hidden,false);
          assert.equal(calls.length,2);assert.equal(progressTimers.size,0);
        })()""")

    def test_shell_call_and_result_are_one_card_without_repeating_saved_or_legacy_records(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'Get-ChildItem',description:'파일 확인',timeout:5000,extra:{keep:'literal'}});
          active.executions=[{id:'shell-a',runId:'run-a',tool:'PowerShell',command:'Get-ChildItem',output:'file.csv',state:'completed'}];
          active.toolActivity=[{id:'shell-a',runId:'run-a',tool:'PowerShell',state:'completed',action:'중복 명령'}];
          const shell=(seq,kind,text)=>({...record(seq,text),kind,tool:'PowerShell',toolUseId:'shell-a'});
          api=async()=>page([record(1,'먼저 확인합니다'),shell(2,'tool_input',raw),{...shell(3,'tool_result','file.csv'),isError:false},record(4,'확인했습니다')]);
          openScope('run-a');await flushProgress();const list=find('.progress-records');assert.equal(list.children.length,3);assertSummaryOnly();
          const card=list.children[1];assert.ok(card.classList.contains('progress-command-record'));assert.equal(card.dataset.executionState,'completed');assert.match(textOf(card),/파일 확인/);
          assert.doesNotMatch(textOf(card),/Get-ChildItem|timeout|file.csv/);assert.equal(find('.progress-executions'),null);assert.equal(find('.progress-legacy-record'),null);
          button('원문 출력').onclick();assert.equal(find('.progress-records').children.length,4);assert.equal(rawText(2),raw);assert.equal(rawText(3),'file.csv');assert.equal(find('.progress-saved-record'),null);assert.equal(calls.length,0);
        })()""")

    def test_shell_pairing_never_guesses_from_command_text_or_crosses_run_parent_or_tool(self):
        self.run_case(r"""(async()=>{
          const call=(seq,id,run='run-a',parent='',tool='Bash')=>({...record(seq,'{"command":"echo same"}',run),kind:'tool_input',tool,toolUseId:id,parentToolUseId:parent});
          const result=(seq,id,run='run-a',parent='',tool='Bash')=>({...record(seq,'output '+seq,run),kind:'tool_result',tool,toolUseId:id,parentToolUseId:parent,isError:false});
          api=async()=>page([call(1,'one'),result(2,'two'),call(3,'one','run-b'),result(4,'one','run-b'),call(5,'one','run-a','child'),result(6,'one','run-a','child'),result(7,'one','run-a','','PowerShell')]);
          openScope();await flushProgress();const commands=find('.progress-records').children;assertSummaryOnly();
          assert.equal(commands.length,5);assert.equal(new Set(commands.map(node=>node.dataset.commandKey)).size,5);
          assert.equal(commands[0].dataset.executionState,'requested');assert.equal(commands.find(node=>node.querySelector('.progress-child')).dataset.executionState,'completed');
          button('원문 출력').onclick();assert.equal(find('.progress-records').children.length,7);assert.equal(rawText(6),'output 6');
        })()""")

    def test_companion_pairs_cross_page_boundaries_without_changing_cursor_or_duplicating_cards(self):
        self.run_case(r"""(async()=>{
          const input={...record(10,'{"command":"echo boundary"}'),kind:'tool_input',tool:'Bash',toolUseId:'boundary'};
          const result={...record(61,'boundary output'),kind:'tool_result',tool:'Bash',toolUseId:'boundary',isError:false};
          api=async(path)=>{calls.push({path});return path.includes('before=61')?page([input,record(11)],false,{companions:[result]}):page([result,record(62)],true,{nextBefore:61,companions:[input]});};
          openScope();await flushProgress();assert.equal(find('.progress-records').children.length,2);assert.equal(find('.progress-command-record').dataset.executionState,'completed');assertSummaryOnly();
          button('이전 기록 50개 보기').onclick();await flushProgress();assert.match(calls[1].path,/before=61/);
          assert.equal(find('.progress-records').children.filter(node=>node.classList.contains('progress-command-record')).length,1);assert.equal(find('.progress-records').children.length,3);
          button('원문 출력').onclick();assert.equal(rawText(10),input.text);assert.equal(rawText(61),result.text);assert.equal(find('.progress-records').children.length,4);
        })()""")

    def test_evicted_primary_result_is_retained_only_as_its_visible_input_companion(self):
        self.run_case(r"""(async()=>{
          const input={...record(125,'{"command":"echo retained result"}'),kind:'tool_input',tool:'Bash',toolUseId:'old-shell'};
          const result={...record(255,'original result'),kind:'tool_result',tool:'Bash',toolUseId:'old-shell',isError:false};
          api=async(path)=>{const before=Number(path.match(/before=(\d+)/)?.[1]||301),end=before-1;
            const records=Array.from({length:50},(_,i)=>{const seq=end-49+i;return seq===125?input:seq===255?result:record(seq);});
            return page(records,end>50,{progress:meta(300),companions:end===300?[input]:end===150?[result]:[]});};
          openScope();await flushProgress();for(let i=0;i<5;i++){button('이전 기록 50개 보기').onclick();await flushProgress();}
          const card=find('.progress-command-record');assert.ok(card);assert.equal(card.dataset.executionState,'completed');assert.ok(find('.progress-records').children.length<=250);assertSummaryOnly();
          button('원문 출력').onclick();assert.equal(rawText(255),'original result');assert.equal(rawText(125),input.text);
          button('최신 내용 보기').onclick();await flushProgress();assert.equal(rawText(255),'original result');
        })()""")

    def test_explicit_empty_success_error_pending_and_interrupted_keep_distinct_meaning(self):
        self.run_case(r"""(async()=>{
          const input=id=>({...record(id,'{"command":"echo state"}'),kind:'tool_input',tool:'Bash',toolUseId:'state-'+id});
          api=async()=>page([input(1),{...record(2,''),kind:'tool_result',tool:'Bash',toolUseId:'state-1',isError:false},input(3),{...record(4,''),kind:'tool_result',tool:'Bash',toolUseId:'state-3',isError:true},input(5)]);
          openScope('run-a');await flushProgress();let list=find('.progress-records').children;assertSummaryOnly();
          assert.equal(list[0].dataset.executionState,'completed');assert.match(textOf(list[0]),/출력 내용이 없는 응답/);assert.doesNotMatch(textOf(list[0]),/성공|완료/);
          assert.equal(list[1].dataset.executionState,'error');assert.match(textOf(list[1]),/오류/);
          assert.equal(list[2].dataset.executionState,'requested');assert.match(textOf(list[2]),/기다리고/);
          active.state='done';progress.activityChanged();list=find('.progress-records').children;assert.equal(list[2].dataset.executionState,'interrupted');assert.match(textOf(list[2]),/완료 결과는 확인하지/);
          button('원문 출력').onclick();assert.equal(rawText(2),'');assert.equal(rawText(4),'');
        })()""")

    def test_unknown_result_does_not_invent_success_and_missing_input_stays_visible(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([{...record(1,'literal received output'),kind:'tool_result',tool:'Bash',toolUseId:'unknown'}]);
          openScope('run-a');await flushProgress();const card=find('.progress-command-record');assertSummaryOnly();
          assert.equal(card.dataset.executionState,'received');assert.match(textOf(card),/응답을 받았/);assert.doesNotMatch(textOf(card),/성공|실행 완료/);
          button('원문 출력').onclick();assert.equal(rawText(1),'literal received output');assert.equal(find('.progress-records').children.length,1);
        })()""")

    def test_sanitized_progress_is_authoritative_and_full_extra_input_fields_are_literal(self):
        self.run_case(r"""(async()=>{
          const danger='<img src=x onerror=alert(1)>',raw=JSON.stringify({command:'echo [redacted]',description:'안전한 표시',timeout:99,extra:danger});
          active.executions=[{id:'safe',runId:'run-a',tool:'Bash',command:'echo RAW_SECRET',output:'RAW_SECRET',state:'completed'}];
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'safe'}, {...record(2,'[redacted]'),kind:'tool_result',tool:'Bash',toolUseId:'safe',isError:false}]);
          openScope('run-a');await flushProgress();assertSummaryOnly();assert.match(textOf(find('.progress-command-record')),/안전한 표시/);assert.doesNotMatch(textOf(find('.progress-records')),/RAW_SECRET|onerror|echo/);
          assert.equal(find('.progress-source-note'),null);button('원문 출력').onclick();assert.equal(rawText(1),raw);assert.equal(rawText(2),'[redacted]');assert.equal(host.querySelector('img'),null);assert.equal(find('.progress-saved-record'),null);
        })()""")

    def test_live_saved_fallback_keeps_empty_run_legacy_and_deduplicates_only_identical_root_tool(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'historic',tool:'Bash',command:'echo no-run',output:'legacy output',state:'completed',startedAt:10},
            {id:'child-shared',runId:'run-a',tool:'Bash',command:'echo root',output:'root output',state:'completed',startedAt:20}];
          active.toolActivity=[{id:'historic',tool:'Bash',action:'old duplicate',state:'completed'},
            {id:'child-shared',runId:'run-a',tool:'Bash',parentToolUseId:'parent',action:'child summary',state:'completed'},
            {id:'read',runId:'run-a',tool:'Read',target:'keep.txt',state:'completed'}];
          api=async()=>{throw Error('isolated read failed');};openScope();await flushProgress();
          const list=find('.progress-records').children;assert.equal(list.length,4);assert.equal(list.filter(node=>node.classList.contains('progress-command-record')).length,2);
          assertSummaryOnly();assert.doesNotMatch(textOf(find('.progress-records')),/echo no-run/);
          assert.equal(list.filter(node=>node.classList.contains('progress-legacy-record')).length,2);
          button('원문 출력').onclick();assert.match(textOf(find('.progress-records')),/echo no-run/);openScope('run-a');await flushProgress();assert.equal(find('.progress-records').children.length,3);assert.doesNotMatch(textOf(find('.progress-records')),/no-run/);
        })()""")

    def test_pair_refresh_preserves_raw_input_dom_complete_output_and_toolbar_focus(self):
        self.run_case(r"""(async()=>{
          let output='x'.repeat(2000),revision=1;
          api=async()=>page([{...record(1,'{"command":"echo long"}'),kind:'tool_input',tool:'Bash',toolUseId:'long'},
            {...record(2,output),kind:'tool_result',tool:'Bash',toolUseId:'long',isError:false}],false,{progress:meta(2,2,revision)});
          openScope('run-a');await flushProgress();assertSummaryOnly();button('원문 출력').onclick();button('원문 출력').focus();
          const originalInput=find('.progress-records').children[0];output+=' newer';revision=2;progress.metadata(meta(2,2,revision));await runProgressTimer();
          assert.equal(rawText(2),output);assert.equal(find('.progress-records').children[0],originalInput);assert.equal(document.activeElement,button('원문 출력'));assert.equal(find('.progress-records').children.length,2);
          button('전체 내역').onclick();assertSummaryOnly();assert.equal(find('.progress-records').children.length,1);assert.equal(find('.progress-command-record').dataset.executionState,'completed');
        })()""")

    def test_unchanged_metadata_does_not_regroup_stringify_or_rebuild_large_output_cards(self):
        self.run_case(r"""(async()=>{
          api=async()=>page([{...record(1,'{"command":"echo large"}'),kind:'tool_input',tool:'Bash',toolUseId:'large'},
            {...record(2,'x'.repeat(60000)),kind:'tool_result',tool:'Bash',toolUseId:'large',isError:false}]);
          openScope('run-a');await flushProgress();const card=find('.progress-command-record'),original=JSON.stringify;let serializations=0,heightReads=0;
          Object.defineProperty(find('.progress-scroll'),'scrollHeight',{get:()=>{heightReads++;return 100;}});
          JSON.stringify=(...args)=>{serializations++;return original(...args);};
          for(let i=0;i<30;i++){progress.metadata(meta(2));progress.activityChanged();}
          JSON.stringify=original;assert.equal(serializations,0);assert.equal(heightReads,0);assert.equal(find('.progress-command-record'),card);assert.equal(progressTimers.size,0);
        })()""")

    def test_foreign_companion_is_rejected_without_replacing_existing_timeline(self):
        self.run_case(r"""(async()=>{
          const input={...record(1,'{"command":"echo one"}'),kind:'tool_input',tool:'Bash',toolUseId:'one'};
          api=async()=>page([input]);openScope('run-a');await flushProgress();const card=find('.progress-command-record');
          api=async()=>page([input],false,{companions:[{...record(9,'wrong'),kind:'tool_result',tool:'Bash',toolUseId:'other',isError:false}]});
          button('최신 내용 보기').onclick();await flushProgress();assert.equal(find('.progress-command-record'),card);assert.match(find('.progress-state').textContent,/명령 기록의 응답/);
          assert.equal(find('.progress-execution-output'),null);
        })()""")

    def test_malformed_or_truncated_input_is_preserved_without_command_text_guessing(self):
        self.run_case(r"""(async()=>{
          const raw='{"command":"cut off <script>alert(1)</script>';
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'cut',truncated:true},
            {...record(2,'received'),kind:'tool_result',tool:'Bash',toolUseId:'cut',isError:false}]);
          openScope('run-a');await flushProgress();assertSummaryOnly();assert.doesNotMatch(textOf(find('.progress-records')),/command|cut off|script|alert/);assert.ok(find('.progress-truncated'));
          button('원문 출력').onclick();assert.equal(rawText(1),raw);assert.equal(rawText(2),'received');assert.equal(host.querySelector('script'),null);assert.ok(find('.progress-truncated'));
        })()""")

    def test_existing_detailed_log_loads_before_showing_older_saved_command_fields(self):
        self.run_case(r"""(async()=>{
          active.executions=[{id:'guard',runId:'run-a',tool:'Bash',command:'echo RAW_SECRET',output:'RAW_SECRET',state:'completed'}];
          let reply;api=()=>new Promise(resolve=>reply=resolve);progress.reset('A',meta(2),'run-a');openScope('run-a');
          assert.equal(find('.progress-command-record'),null);assert.match(find('.progress-state').textContent,/불러오고/);
          reply(page([{...record(1,'{"command":"echo [redacted]"}'),kind:'tool_input',tool:'Bash',toolUseId:'guard'},
            {...record(2,'[redacted]'),kind:'tool_result',tool:'Bash',toolUseId:'guard',isError:false}]));await flushProgress();
          assertSummaryOnly();assert.doesNotMatch(textOf(find('.progress-records')),/RAW_SECRET/);button('원문 출력').onclick();assert.equal(rawText(1),'{"command":"echo [redacted]"}');assert.equal(rawText(2),'[redacted]');assert.equal(find('.progress-saved-record'),null);
        })()""")

    def test_readable_never_builds_payload_details_and_raw_switch_reuses_full_text_dom(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'echo details',extra:'x'.repeat(6000)});
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'lazy'},
            {...record(2,'done'),kind:'tool_result',tool:'Bash',toolUseId:'lazy',isError:false}]);
          openScope('run-a');await flushProgress();assertSummaryOnly();assert.doesNotMatch(textOf(find('.progress-records')),/echo details|xxxx/);
          button('원문 출력').onclick();const input=find('.progress-records').children[0],text=input.querySelector('pre');assert.equal(text.textContent,raw);assert.equal(find('.progress-text-toggle'),null);
          for(let i=0;i<3;i++){button('전체 내역').onclick();assertSummaryOnly();button('원문 출력').onclick();assert.equal(find('.progress-records').children[0],input);assert.equal(input.querySelector('pre'),text);assert.equal(text.textContent,raw);}
        })()""")

    def test_older_page_reuses_unchanged_pair_without_serializing_its_long_output_again(self):
        self.run_case(r"""(async()=>{
          const input={...record(10,'{"command":"echo long"}'),kind:'tool_input',tool:'Bash',toolUseId:'cached'},
            result={...record(11,'x'.repeat(60000)),kind:'tool_result',tool:'Bash',toolUseId:'cached',isError:false};
          api=async(path)=>path.includes('before=10')?page([record(1,'older')],false,{progress:meta(12)}):page([input,result,record(12)],true,{nextBefore:10,progress:meta(12)});
          openScope('run-a');await flushProgress();const card=find('.progress-command-record'),original=JSON.stringify;let signatures=0;
          JSON.stringify=(value,...args)=>{if(Array.isArray(value)&&value[0]==='command')signatures++;return original(value,...args);};
          button('이전 기록 50개 보기').onclick();await flushProgress();JSON.stringify=original;
          assert.equal(signatures,0);assert.equal(find('.progress-command-record'),card);assert.equal(find('.progress-records').children.length,3);
        })()""")

    def test_cached_raw_input_and_latest_result_survive_updates_in_both_modes(self):
        self.run_case(r"""(async()=>{
          const raw=JSON.stringify({command:'echo preserve',extra:'x'.repeat(6000)});let revision=1;
          api=async()=>page([{...record(1,raw),kind:'tool_input',tool:'Bash',toolUseId:'retained'},
            {...record(2,'result '+revision),kind:'tool_result',tool:'Bash',toolUseId:'retained',isError:false}],false,{progress:meta(2,2,revision)});
          openScope('run-a');await flushProgress();button('원문 출력').onclick();const input=find('.progress-records').children[0];assert.equal(rawText(1),raw);
          button('전체 내역').onclick();
          for(revision=2;revision<=3;revision++){progress.metadata(meta(2,2,revision));await runProgressTimer();assertSummaryOnly();assert.equal(find('.progress-records').children.length,1);}
          button('원문 출력').onclick();assert.equal(rawText(1),raw);assert.equal(find('.progress-records').children[0],input);assert.equal(rawText(2),'result 3');
          revision=4;progress.metadata(meta(2,2,revision));await runProgressTimer();assert.equal(rawText(2),'result 4');assert.equal(find('.progress-records').children[0],input);
        })()""")

    def test_readable_task_patch_and_python_command_match_reported_state_without_payload(self):
        self.run_case(r"""(async()=>{
          const command='python -X utf8 -c "from pathlib import Path; print(Path.cwd())"';
          const task=JSON.stringify({task_id:'job-private-id',task_type:'local_bash',status:'running',description:'이전 작업 설명',summary:command,output_file:'C:/private/output.json',patch:{status:'completed',description:'',summary:command}});
          const input=JSON.stringify({command,description:'분석할 파일을 확인합니다.',timeout:15000});
          const rows=[{...record(1,task),kind:'task',title:'작업자 진행'},
            {...record(2,input),kind:'tool_input',tool:'Bash',toolUseId:'python'},
            {...record(3,'{"rows":[1,2],"debug":"raw-private-detail"}'),kind:'tool_result',tool:'Bash',toolUseId:'python',isError:false}];
          api=async()=>page(rows);openScope('run-a');await flushProgress();assertSummaryOnly();
          const list=find('.progress-records');assert.equal(list.children[0].querySelector('strong').textContent,'추가 작업 완료');
          assert.equal(list.children[0].querySelector('.progress-record-summary').textContent,'추가 작업자의 완료 보고를 받았어요.');
          assert.match(textOf(list.children[1]),/분석할 파일을 확인/);assert.doesNotMatch(textOf(list),/python|Path|task_id|local_bash|output_file|private|timeout|rows|이전 작업 설명|진행 중/);
          button('원문 출력').onclick();rows.forEach(row=>assert.equal(rawText(row.seq),row.text));
        })()""")

    def test_readable_human_excerpt_omits_fenced_inline_indented_and_json_payload(self):
        self.run_case(r"""(async()=>{
          const assistant='파일 구조를 확인하고 있습니다.\n```python\nprint("FENCED_SECRET")\n```\n`python -c INLINE_SECRET` 실행 내용은 원문에 있습니다.\n    import INDENTED_SECRET\n{"secret":"JSON_SECRET"}\n다음 설명입니다. '+ '긴 설명입니다. '.repeat(100);
          const rows=[record(1,assistant),{...record(2,'{"message":"자료 두 개를 확인했습니다.","raw":"HIDDEN_JSON_BODY"}'),kind:'result'},
            {...record(3,'다음 단계를 확인합니다.\npython -c COMMAND_SECRET\nconst raw = "CODE_SECRET";'),kind:'notice'}];
          api=async()=>page(rows);openScope('run-a');await flushProgress();assertSummaryOnly();
          const summaries=find('.progress-records').children.map(row=>row.querySelector('.progress-record-summary').textContent);
          assert.match(summaries[0],/파일 구조를 확인/);assert.match(summaries[1],/자료 두 개를 확인/);assert.match(summaries[2],/다음 단계를 확인/);assert.ok(summaries.every(text=>text.length<=180));
          assert.doesNotMatch(textOf(find('.progress-records')),/FENCED_SECRET|INLINE_SECRET|INDENTED_SECRET|JSON_SECRET|HIDDEN_JSON_BODY|COMMAND_SECRET|CODE_SECRET|```|"message"/);
          button('원문 출력').onclick();rows.forEach(row=>assert.equal(rawText(row.seq),row.text));assert.equal(find('.progress-text-toggle'),null);
        })()""")

    def test_readable_known_targets_and_reported_errors_are_useful_without_guessing_success(self):
        self.run_case(r"""(async()=>{
          const rows=[{...record(1,'{"file_path":"C:/internal/reports/매출표.csv","offset":120,"limit":40}'),kind:'tool_input',tool:'Read'},
            {...record(2,'{"skill":"company:report","args":"private args"}'),kind:'tool_input',tool:'Skill'},
            {...record(3,'{"summary":"검토할 자료 두 개를 찾았습니다.","rows":[1,2]}'),kind:'tool_result',tool:'mcp__reports__search',isError:false},
            {...record(4,'{"message":"자료에 접근할 권한이 없습니다."}'),kind:'tool_result',tool:'Read',isError:true},
            {...record(5,'{"status":"running","description":"기존 상태","patch":{"status":"failed","summary":"필수 파일을 찾지 못했습니다."}}'),kind:'task'},
            {...record(6,'{"outcome":"failure","stderr":"python RAW_HOOK_COMMAND","output":"RAW_HOOK_OUTPUT"}'),kind:'hook'}];
          api=async()=>page(rows);openScope('run-a');await flushProgress();assertSummaryOnly();const list=find('.progress-records').children;
          assert.match(textOf(list[0]),/매출표.csv/);assert.doesNotMatch(textOf(list[0]),/internal|offset|limit/);assert.match(textOf(list[1]),/company:report/);
          assert.match(textOf(list[2]),/검토할 자료 두 개/);assert.equal(list[2].querySelector('strong').textContent,'도구 응답 수신');assert.doesNotMatch(textOf(list[2]),/성공|완료/);
          assert.match(textOf(list[3]),/오류|권한/);assert.match(textOf(list[4]),/추가 작업 오류/);assert.match(textOf(list[4]),/필수 파일/);assert.match(textOf(list[5]),/오류/);
          assert.doesNotMatch(textOf(find('.progress-records')),/private args|RAW_HOOK_COMMAND|RAW_HOOK_OUTPUT|"rows"/);
          button('원문 출력').onclick();rows.forEach(row=>assert.equal(rawText(row.seq),row.text));
        })()""")

    def test_readable_legacy_and_saved_shell_do_not_leak_command_descriptions_or_payload(self):
        self.run_case(r"""(async()=>{
          active.state='done';const command='python -c "print(123)"';
          active.executions=[{id:'saved',runId:'run-a',tool:'Bash',state:'completed',command,description:command,output:'{"secret":"RAW_SAVED_OUTPUT"}'}];
          active.toolActivity=[{id:'legacy',runId:'run-a',tool:'Bash',state:'completed',action:command,target:'{"raw":"RAW_LEGACY_TARGET"}'}];
          api=async()=>page([]);openScope('run-a');await flushProgress();assertSummaryOnly();assert.equal(find('.progress-records').children.length,2);
          assert.doesNotMatch(textOf(find('.progress-records')),/python|print|RAW_SAVED_OUTPUT|RAW_LEGACY_TARGET|성공|실행 완료/);
          button('원문 출력').onclick();assert.match(textOf(find('.progress-saved-record')),/python -c/);assert.match(textOf(find('.progress-saved-record')),/RAW_SAVED_OUTPUT/);
          assert.equal(find('.progress-legacy-record').querySelector('pre').textContent,'{"raw":"RAW_LEGACY_TARGET"}');assert.match(textOf(find('.progress-legacy-record')),/원문은 포함되지/);
        })()""")

    def test_explicit_metadata_keeps_unpunctuated_english_and_parenthesized_filename(self):
        self.run_case(r"""(async()=>{
          const rows=[{...record(1,JSON.stringify({file_path:'C:/internal/reports/report (final).csv'})),kind:'tool_input',tool:'Read'},
            {...record(2,JSON.stringify({description:'Read sales report',command:'python -c "print(123)"'})),kind:'tool_input',tool:'Bash',toolUseId:'description'},
            {...record(3,JSON.stringify({message:'Permission denied'})),kind:'tool_result',tool:'Read',isError:true},
            {...record(4,JSON.stringify({status:'completed',summary:'Report is ready'})),kind:'task'},
            {...record(5,JSON.stringify({description:'python -c "print(456)"'})),kind:'tool_input',tool:'mcp__reports__read'}];
          api=async()=>page(rows);openScope('run-a');await flushProgress();assertSummaryOnly();
          const list=find('.progress-records').children;
          assert.match(textOf(list[0]),/report \(final\)\.csv/);assert.doesNotMatch(textOf(list[0]),/internal|C:\//);
          assert.match(textOf(list[1]),/Read sales report/);assert.match(textOf(list[2]),/Permission denied/);assert.match(textOf(list[2]),/오류/);
          assert.match(textOf(list[3]),/Report is ready/);assert.doesNotMatch(textOf(find('.progress-records')),/python|print\(123\)|print\(456\)|"command"/);
          button('원문 출력').onclick();rows.forEach(row=>assert.equal(rawText(row.seq),row.text));
        })()""")

    def test_module_loads_before_app_and_old_short_activity_list_is_removed(self):
        markup = (ROOT / "local_app/web/index.html").read_text(encoding="utf-8")
        self.assertLess(markup.index('src="/progress-view.js"'), markup.index('src="/app.js"'))
        self.assertEqual(1, markup.count('id="progress-view"'))
        self.assertNotIn('id="activity"', markup)


if __name__ == "__main__":
    unittest.main()
