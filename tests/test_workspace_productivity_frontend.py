"""Deterministic UI regressions for streaming, copied drops, and queued work."""
from pathlib import Path
import json
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS as BASE_HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]
HARNESS = BASE_HARNESS.replace("const scenario=process.argv[3];", r"""
Element.prototype.addEventListener=function(name,fn){this.listeners??={};(this.listeners[name]??=[]).push(fn);};
Element.prototype.contains=function(node){for(let n=node;n;n=n.parent)if(n===this)return true;return false;};
context.document.listeners={};context.document.addEventListener=function(name,fn){(this.listeners[name]??=[]).push(fn);};
context.frames=new Map();context.timers=new Map();let serial=0;
context.requestAnimationFrame=fn=>{context.frames.set(++serial,fn);return serial;};
context.cancelAnimationFrame=id=>context.frames.delete(id);
context.setTimeout=fn=>{context.timers.set(++serial,fn);return serial;};
context.clearTimeout=id=>context.timers.delete(id);
context.crypto={randomUUID:()=>`request-${++serial}`};
context.flatText=function flatText(node){return [node.textContent||'',...(node.children||[]).map(flatText)].join(' ');};
const modules=JSON.parse(process.argv[4]);
if(modules.some(file=>file.endsWith('chat-tools.js'))){
  const hints=new Element();hints.className='composer-trigger-hints';get('composer-input-hints').append(hints);
  context.window={addEventListener(){},removeEventListener(){}};
  context.innerWidth=1000;context.innerHeight=600;
  get('composer').getBoundingClientRect=()=>({top:490,right:990});
  context.document.createElement=tag=>Object.assign(new Element(tag),{style:{}});
  context.Option=class extends Element {constructor(label,value){super('option');this.textContent=label;this.value=value;}};
  Element.prototype.add=Element.prototype.append;
}
for(const file of modules)vm.runInContext(fs.readFileSync(file,'utf8'),context,{filename:file});
const scenario=process.argv[3];
""")
SETUP = r"""
active={id:'A',title:'업무 A',workspace:'C:/fixture/A',state:'running',trusted:true,messages:[]};sessions=[{...active}];
const emit=(node,name,event={})=>{for(const fn of node.listeners?.[name]||[])fn(event);};
const flushTimers=()=>{const batch=[...timers.values()];timers.clear();for(const fn of batch)fn();};
const flushFrames=()=>{const batch=[...frames.values()];frames.clear();for(const fn of batch)fn();};
const settle=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
"""


@unittest.skipUnless(NODE, "Node.js is required for productivity UI checks")
class WorkspaceProductivityFrontendTests(unittest.TestCase):
    def run_case(self, script, modules=()):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), SETUP + script,
             json.dumps([str(ROOT / f"local_app/web/{module}.js") for module in modules])],
            input=HARNESS, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_fragments_are_batched_and_final_message_supersedes_pending_fragments(self):
        self.run_case(r"""
          renderDelta({messageId:'one',text:'첫 '});renderDelta({messageId:'one',text:'응답'});
          assert.equal(streaming.size,0);assert.equal(timers.size,1);
          flushTimers();flushFrames();
          assert.equal(streaming.get('one:0').querySelector('.message-body').textContent,'첫 응답');
          renderDelta({messageId:'one',text:' 오래된 부분'});
          renderMessage({role:'assistant',messageId:'one',text:'최종 응답'});
          flushTimers();flushFrames();assert.equal(streaming.size,0);
          assert.match(flatText($('conversation')),/최종 응답/);assert.doesNotMatch(flatText($('conversation')),/오래된 부분/);
        """, ("rendering",))

    def test_reading_upward_cancels_pending_scroll_until_explicit_latest(self):
        self.run_case(r"""
          const area=$('work-area');area.scrollHeight=1000;area.clientHeight=100;area.scrollTop=900;
          WorkspaceStream.changed();emit(area,'wheel',{deltaY:-100});area.scrollTop=500;
          flushFrames();assert.equal(area.scrollTop,500);assert.equal($('latest-response').hidden,false);
          renderDelta({messageId:'one',text:'추가'});flushTimers();flushFrames();flushFrames();
          assert.equal(area.scrollTop,500);$('latest-response').onclick();assert.equal(area.scrollTop,1000);
          assert.equal($('latest-response').hidden,true);
        """, ("rendering",))

    def test_pending_stream_cannot_leak_into_another_session(self):
        self.run_case(r"""
          renderDelta({messageId:'one',text:'A 답변'});WorkspaceStream.reset();
          active={id:'B',state:'idle'};flushTimers();flushFrames();
          assert.equal(streaming.size,0);assert.doesNotMatch(flatText($('conversation')),/A 답변/);
        """, ("rendering",))

    def test_hidden_window_flushes_on_batch_timer_without_raf_or_polling_timer(self):
        self.run_case(r"""
          document.hidden=true;$('prompt').value='작성 중인 질문';attachments=['C:/kept.csv'];
          renderDelta({messageId:'one',text:'숨겨진 창의 응답'});
          assert.equal(timers.size,1);flushTimers();
          assert.equal(streaming.get('one:0').querySelector('.message-body').textContent,'숨겨진 창의 응답');
          assert.equal(frames.size,0);assert.equal(timers.size,0);
          assert.equal($('prompt').value,'작성 중인 질문');assert.equal(attachments[0],'C:/kept.csv');
        """, ("rendering",))

    def test_visibility_change_releases_pending_batch_and_keeps_read_position(self):
        self.run_case(r"""
          const area=$('work-area');area.scrollHeight=1000;area.scrollTop=350;area.clientHeight=100;
          emit(area,'wheel',{deltaY:-10});renderDelta({messageId:'one',text:'도착한 답변'});
          document.hidden=true;emit(document,'visibilitychange');
          assert.equal(timers.size,0);assert.equal(frames.size,0);
          assert.match(flatText($('conversation')),/도착한 답변/);
          document.hidden=false;emit(document,'visibilitychange');flushFrames();
          assert.equal(area.scrollTop,350);assert.equal(WorkspaceStream.isFollowing(),false);
        """, ("rendering",))

    def test_suspended_timers_and_frames_cannot_grow_pending_or_visible_text(self):
        self.run_case(r"""
          document.hidden=true;
          const received=[];let buffered=0;
          for(let i=0;i<50;i++){
            const text=String(i).padStart(2,'0')+'x'.repeat(29998);buffered+=text.length;
            WorkspaceStream.enqueue({messageId:'one',text},data=>{received.push(data.text);buffered-=data.text.length;applyDelta(data);});
            assert.ok(buffered<=100000);assert.ok(timers.size<=1);assert.equal(frames.size,0);
          }
          flushTimers();const article=streaming.get('one:0');
          assert.ok(article.dataset.streamText.length<=100000);
          assert.ok(article.querySelector('.message-body').textContent.length<=100000);
          assert.ok(article.querySelector('.message-truncated'));
          assert.equal(received.join('').slice(0,8),'00xxxxxx');
          assert.equal(timers.size,0);
        """, ("rendering",))

    def test_long_final_replaces_partial_releases_duplicate_text_and_limits_markup_nodes(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'partial'.repeat(20000)});
          const partial=streaming.get('one:0');assert.equal(partial.dataset.streamText.length,100000);
          const final='**final**\n'.repeat(20000);
          const article=renderMessage({role:'assistant',messageId:'one',text:final});
          assert.equal(article,partial);assert.equal(streaming.size,0);
          assert.equal(article.dataset.streamText,undefined);
          assert.equal(article.dataset.streamTruncated,undefined);
          assert.equal(article.querySelector('.message-body').textContent.length,100000);
          assert.ok(article.querySelector('.message-body').children.length<10);
          assert.ok(article.querySelector('.message-truncated'));
          assert.equal(article.classList.contains('streaming'),false);
        """, ("rendering",))

    def test_many_completed_messages_keep_live_stream_pending_user_and_approval_controls(self):
        self.run_case(r"""
          $('prompt').value='지우지 않을 초안';const control=el('button','승인');$('requests').append(control);
          applyDelta({messageId:'live',text:'진행 중 답변'});const live=streaming.get('live:0');
          const pending=renderMessage({role:'user',text:'보내는 요청'});pending.classList.add('pending');
          for(let i=0;i<220;i++)renderMessage({role:'assistant',text:'reply-'+i});
          const messages=$('conversation').children.filter(node=>node.classList.contains('message'));
          assert.ok(messages.length<=150);assert.ok(messages.includes(live));assert.ok(messages.includes(pending));
          assert.equal(streaming.get('live:0'),live);assert.equal($('requests').children[0],control);
          assert.equal($('prompt').value,'지우지 않을 초안');
          assert.ok($('conversation').querySelector('.conversation-limit'));
          assert.match(flatText($('conversation')),/reply-219/);assert.doesNotMatch(flatText($('conversation')),/reply-0 /);
        """)

    def test_text_budget_and_ui_mirror_are_bounded_without_mutating_initial_iteration(self):
        self.run_case(r"""
          active.messages=Array.from({length:170},(_,i)=>({role:'assistant',text:String(i)+':'+('x'.repeat(60000))}));
          const initial=active.messages;let visited=0;
          initial.forEach(message=>{visited++;renderMessage(message);});
          assert.equal(visited,170);assert.equal(initial.length,170);
          assert.ok(active.messages.length<=150);
          assert.ok(active.messages.reduce((sum,row)=>sum+row.text.length,0)<=500000);
          const messages=$('conversation').children.filter(node=>node.classList.contains('message'));
          assert.ok(messages.reduce((sum,node)=>sum+Number(node.dataset.messageSize),0)<=500000);
          assert.ok(messages.length<=150);assert.match(flatText(messages.at(-1)),/169:/);
        """)

    def test_stream_fragments_keep_history_reference_and_append_to_existing_text_node(self):
        self.run_case(r"""
          active.messages=Array.from({length:150},(_,i)=>({role:'assistant',text:'history '+i}));
          applyDelta({messageId:'live',text:'first'});
          const history=active.messages,article=streaming.get('live:0'),body=article.querySelector('.message-body');
          const text={nodeType:3,data:'first',get length(){return this.data.length;},appendData(value){this.data+=value;}};
          body.replaceChildren(text);body.childNodes=body.children;
          for(let i=0;i<100;i++)applyDelta({messageId:'live',text:' next'});
          assert.equal(active.messages,history);assert.equal(history.length,150);
          assert.equal(body.firstChild,text);assert.equal(text.data,'first'+' next'.repeat(100));
          assert.equal(article.dataset.streamText,text.data);
          renderMessage({role:'assistant',messageId:'live',text:'completed'});
          assert.equal(article.classList.contains('streaming'),false);assert.equal(streaming.size,0);
        """)

    def test_many_simultaneous_text_blocks_still_obey_visible_aggregate_limit(self):
        self.run_case(r"""
          for(let i=0;i<175;i++)applyDelta({messageId:'stream-'+i,text:'x'.repeat(100000)});
          const messages=$('conversation').children.filter(node=>node.classList.contains('message'));
          assert.ok(messages.length<=150);assert.ok(streaming.size<=150);
          assert.ok(messages.reduce((sum,node)=>sum+Number(node.dataset.messageSize),0)<=500000);
          assert.equal(streaming.get('stream-174:0').dataset.streamText.length,100000);
          assert.ok(messages.includes(streaming.get('stream-174:0')));
        """)

    def test_summary_refresh_excludes_transcript_and_preserves_live_active_record(self):
        self.run_case(r"""(async()=>{
          active.messages=[{role:'assistant',text:'current live reply'}];
          active.artifacts=[{name:'current-result.txt'}];
          active.connection={model:'current-model'};active.requests=[{id:'pending-approval'}];
          active.branch={status:'active',childSessionId:'current-child'};active.sessionId='current-child';
          const messages=active.messages,artifacts=active.artifacts,connection=active.connection,requests=active.requests;
          sessions=[{id:'A',title:'old title',workspace:active.workspace,state:'running'},
                    {id:'B',title:'other task',workspace:'C:/fixture/B',state:'idle'}];
          let reply,requested;api=path=>{requested=path;return new Promise(resolve=>reply=resolve);};
          const refresh=refreshSessionMeta();messages.push({role:'assistant',text:'newer streamed completion'});
          reply({id:'A',title:'updated title',workspace:active.workspace,created:1,updated:9,pinned:true,state:'done',artifactCount:2,
                 messages:[{role:'assistant',text:'LARGE PRIVATE TRANSCRIPT '+('x'.repeat(100000))}],
                 artifacts:[{name:'cached-file',preview:'UNNEEDED ARTIFACT BODY'}],
                 requests:[{input:{secret:'UNNEEDED APPROVAL BODY'}}],
                 connection:{model:'stale-model'},branch:{status:'pending'},sessionId:'stale-session'});
          await refresh;
          assert.equal(requested,'/api/session?id=A');
          const summary=sessions.find(row=>row.id==='A');
          assert.equal(summary.title,'updated title');assert.equal(summary.updated,9);assert.equal(summary.artifactCount,2);
          for(const key of ['messages','artifacts','requests','connection','branch','sessionId'])assert.equal(summary[key],undefined);
          assert.doesNotMatch(JSON.stringify(sessions),/LARGE PRIVATE|UNNEEDED/);
          assert.equal(active.messages,messages);assert.equal(active.artifacts,artifacts);
          assert.equal(active.connection,connection);assert.equal(active.requests,requests);
          assert.equal(active.state,'running');assert.equal(active.sessionId,'current-child');
          assert.equal(active.branch.status,'active');assert.equal(active.messages[1].text,'newer streamed completion');
          assert.equal(sessions.find(row=>row.id==='B').title,'other task');
        })()""")

    def test_branch_result_updates_active_identity_and_branch_actions_without_reselect(self):
        self.run_case(r"""
          active.branch={status:'pending',sourceTaskId:'source',childSessionId:'child-native'};
          active.sessionId=null;active.messages=[{role:'user',text:'first branch request'}];
          $('prompt').value='next draft';const messages=active.messages;
          refreshFiles=async()=>{};refreshResults=async()=>{};refreshSessionMeta=async()=>{};
          selectSession=()=>{throw new Error('Result must not reselect or reconnect the conversation');};
          WorkspaceProductivityActions.update();assert.equal($('branch-open').disabled,true);
          const completed={status:'active',sourceTaskId:'source',childSessionId:'child-native'};
          handleEvent({type:'result',data:{sessionId:'child-native',branch:completed,verification:{state:'unverified'}}});
          assert.equal(active.id,'A');assert.equal(active.state,'done');
          assert.equal(active.sessionId,'child-native');assert.equal(active.branch,completed);
          assert.equal(WorkspaceProductivityActions.canBranch(),true);assert.equal($('branch-open').disabled,false);
          assert.equal($('branch-origin').hidden,false);assert.equal($('branch-origin-status').textContent,'이전 대화를 그대로 가져온 업무 (Branch)');
          assert.equal($('prompt').value,'next draft');assert.equal(active.messages,messages);
        """, ("productivity",))

    def test_answer_branch_origin_reports_the_selected_boundary(self):
        self.run_case(r"""
          active.branch={scope:'answer',status:'pending',sourceTaskId:'source'};
          WorkspaceProductivityActions.update();
          assert.match($('branch-origin-status').textContent,/첫 요청.*선택한 답변/);
          active.branch.status='active';
          WorkspaceProductivityActions.update();
          assert.equal($('branch-origin-status').textContent,'선택한 답변에서 분기한 업무');
        """, ("productivity",))

    def test_uploaded_copy_stays_with_original_task_after_switch(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='A 초안';attachments=['C:/A/existing.txt'];saveDraft();
          api=async()=>({ok:true});
          let reply,call;fetch=(path,options)=>{call={path,options};return new Promise(resolve=>reply=resolve);};
          const file={name:'한글 자료.txt',size:4};
          const event={preventDefault(){},dataTransfer:{types:['Files'],files:[file],getData(){return '';}}};
          const pending=WorkspaceAttachments.drop(event);assert.equal(WorkspaceAttachments.isUploading(),true);await settle();
          assert.match(call.path,/id=A/);assert.equal(call.options.headers['X-File-Name'],encodeURIComponent(file.name));
          assert.equal(call.options.body,file);
          active={id:'B',title:'B',state:'idle'};selectionGeneration++;attachments=[];$('prompt').value='B 초안';
          reply({ok:true,json:async()=>({path:'C:/managed/copy.txt',name:file.name,size:4,copied:true})});await pending;
          assert.equal($('prompt').value,'B 초안');assert.equal(attachments.length,0);
          assert.equal(drafts.get('A').attachments[1],'C:/managed/copy.txt');assert.equal(WorkspaceAttachments.isCopy('C:/managed/copy.txt'),true);
          assert.equal(WorkspaceAttachments.isUploading(),false);assert.equal($('send').disabled,false);
        })()""", ("attachments",))

    def test_internal_file_drag_uses_memory_path_and_rejects_forged_or_stale_drop(self):
        self.run_case(r"""(async()=>{
          let count=0;fetch=async()=>{count++;};const node=el('button');
          const transfer={types:['application/x-company-workspace-file'],value:'',setData(type,value){this.value=value;},getData(){return this.value;}};
          WorkspaceAttachments.makeDraggable(node,'C:/A/original.txt','A');node.ondragstart({dataTransfer:transfer});
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:transfer});assert.equal(attachments[0],'C:/A/original.txt');assert.equal(count,0);
          transfer.value='forged';await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:transfer});assert.equal(attachments.length,1);
          node.ondragstart({dataTransfer:transfer});selectionGeneration++;
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:transfer});assert.equal(attachments.length,1);
        })()""", ("attachments",))

    def test_folder_arrow_opens_but_drag_attaches_without_sending(self):
        self.run_case(r"""(async()=>{
          Object.getPrototypeOf($('files')).getAttribute=function(name){return this.attributes[name]??null;};
          const calls=[];api=async(path)=>{calls.push(path);return {directory:'',parent:null,files:[{name:'자료',path:'C:/fixture/A/자료',relativePath:'자료',kind:'directory'}]};};
          $('prompt').value='작성 중인 요청';await refreshFiles();
          const row=$('files').children[0],folder=row.children[0],arrow=row.children[1];
          assert.equal(folder.draggable,true);assert.match(arrow.title,/폴더 열기/);
          await arrow.onclick();assert.equal(attachments.length,0);assert.equal(calls.length,2);
          const transfer={types:['application/x-company-workspace-file'],value:'',setData(type,value){this.value=value;},getData(){return this.value;}};
          const current=$('files').children[0].children[0];current.ondragstart({dataTransfer:transfer});
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:transfer});
          assert.equal(attachments[0],'C:/fixture/A/자료');assert.equal($('prompt').value,'작성 중인 요청');
          assert.equal(calls.length,2);
        })()""", ("attachments",))

    def test_drop_limits_reject_without_upload_or_losing_existing_draft(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='그대로';attachments=['C:/keep'];let calls=0;fetch=async()=>{calls++;};
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'large.bin',size:50*1024*1024+1}]}});
          assert.equal(calls,0);assert.equal($('prompt').value,'그대로');assert.equal(attachments.length,1);
        })()""", ("attachments",))

    def test_inline_buttons_survive_status_refresh_and_review_rows_can_cancel(self):
        self.run_case(r"""(async()=>{
          let state={revision:1,queue:[{id:'q1',text:'확인할 요청',state:'needs_review'}],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const row=$('inline-queue-list').children[0],remove=row.children[2];
          assert.equal(remove.disabled,false);
          setStatus('running');await WorkspaceWorkflow.refresh();
          assert.equal($('inline-queue-list').children[0],row);
          $('prompt').value='남겨둘 초안';attachments=['C:/draft.txt'];
          api=async(path,body)=>{assert.equal(body.action,'cancel');state={...state,revision:2,queue:[]};return state;};
          await remove.onclick();assert.equal($('inline-queue').hidden,true);
          assert.equal($('prompt').value,'남겨둘 초안');assert.deepEqual([...attachments],['C:/draft.txt']);
        })()""", ("workflow",))

    def test_status_burst_coalesces_dispatch_reads_without_delaying_cancel(self):
        self.run_case(r"""(async()=>{
          const state={revision:1,queue:[{id:'q1',text:'보관된 요청',state:'queued'}],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const reads=[],writes=[];let activeReads=0,maxReads=0;
          api=(path,body,signal)=>{
            if(body){writes.push(body);return Promise.resolve({...state,revision:2,queue:[]});}
            activeReads++;maxReads=Math.max(maxReads,activeReads);
            return new Promise(resolve=>reads.push({signal,finish(value){activeReads--;resolve(value);}}));
          };
          const pending=WorkspaceWorkflow.refresh();
          for(let i=0;i<100;i++)void WorkspaceWorkflow.refresh();
          assert.equal(reads.length,1);assert.equal(reads[0].signal.aborted,false);
          $('prompt').value='작성 중인 내용';attachments=['draft.csv'];
          await $('inline-queue-list').children[0].children[2].onclick();
          assert.equal(writes.length,1);assert.equal(writes[0].action,'cancel');
          assert.equal($('inline-queue').hidden,true);
          // The older read must not resurrect the cancelled row.
          reads[0].finish(state);await settle();assert.equal(reads.length,2);
          assert.equal($('inline-queue').hidden,true);
          reads[1].finish({...state,revision:2,queue:[]});await pending;
          assert.equal(maxReads,1);assert.equal(reads.length,2);
          assert.equal($('prompt').value,'작성 중인 내용');assert.equal(attachments[0],'draft.csv');
        })()""", ("workflow",))

    def test_coalesced_dispatch_read_cannot_leak_across_task_switch(self):
        self.run_case(r"""(async()=>{
          const reads=[];
          api=(path,body,signal)=>new Promise(resolve=>reads.push({path,signal,resolve}));
          const old=WorkspaceWorkflow.refresh();void WorkspaceWorkflow.refresh();
          WorkspaceWorkflow.contextChanged();active={...active,id:'B'};selectionGeneration++;
          const fresh=WorkspaceWorkflow.refresh();
          assert.equal(reads.length,2);assert.equal(reads[0].signal.aborted,true);
          reads[1].resolve({revision:1,queue:[{id:'b',text:'B 요청',state:'queued'}],schedules:[]});await fresh;
          reads[0].resolve({revision:99,queue:[{id:'a',text:'이전 A 요청',state:'queued'}],schedules:[]});await old;
          assert.equal(reads.length,2);assert.equal($('inline-queue-list').children[0].dataset.requestId,'b');
        })()""", ("workflow",))

    def test_event_backlog_yields_to_clicks_without_reordering_or_dropping_events(self):
        self.run_case(r"""(async()=>{
          const abort=new AbortController(),events=Array.from({length:80},(_,i)=>({seq:i+1,type:'status',data:{state:'running'}}));
          let calls=0,clickedAt=null;const received=[];
          handleEvent=event=>received.push(event.seq);
          api=async path=>{if(++calls===1)return {events};assert.match(path,/after=80$/);abort.abort();return {events:[]};};
          const reading=poll('A',0,abort.signal);await settle();
          assert.ok(received.length>0&&received.length<=16);
          setTimeout(()=>{clickedAt=received.length;$('prompt').value='click accepted';},0);
          for(let i=0;i<10&&!abort.signal.aborted;i++){flushTimers();await settle();}
          await reading;
          assert.ok(clickedAt<events.length,'click must run before the backlog is exhausted');
          assert.deepEqual(received,events.map(event=>event.seq));
          assert.equal($('prompt').value,'click accepted');assert.equal(calls,2);
        })()""")

    def test_event_slice_stops_on_task_switch_and_uses_time_budget_on_slow_machine(self):
        self.run_case(r"""(async()=>{
          const abort=new AbortController(),received=[];let clock=0;
          globalThis.performance={now:()=>clock};
          handleEvent=event=>{received.push(event.seq);clock+=3;};
          api=async()=>({events:Array.from({length:60},(_,i)=>({seq:i+1}))});
          const reading=poll('A',0,abort.signal);await settle();
          assert.equal(received.length,3,'slow processing yields on elapsed time before the count limit');
          active={id:'B',state:'idle'};flushTimers();await reading;
          assert.deepEqual(received,[1,2,3]);
        })()""")

    def test_event_poll_recovers_transport_and_server_errors_at_last_delivered_sequence(self):
        self.run_case(r"""(async()=>{
          const abort=new AbortController(),received=[],reads=[];let calls=0;
          handleEvent=event=>received.push(event.seq);
          fetch=async(path,options)=>{
            reads.push(path);assert.equal(options.method,undefined,'recovery may only read events');
            if(++calls===1)return {ok:true,json:async()=>({events:[{seq:1},{seq:2}]})};
            if(calls===2)throw new TypeError('temporary local transport reset');
            if(calls===3)return {ok:false,status:503,json:async()=>({error:'temporarily busy'})};
            if(calls===4)return {ok:true,json:async()=>({events:[{seq:3}]})};
            abort.abort();return {ok:true,json:async()=>({events:[]})};
          };
          const reading=poll('A',0,abort.signal);await settle();
          assert.deepEqual(received,[1,2]);assert.equal(timers.size,1);
          flushTimers();await settle();assert.equal(timers.size,1);
          flushTimers();await reading;
          assert.equal(calls,5);assert.deepEqual(received,[1,2,3]);
          assert.ok(reads.every(path=>new URLSearchParams(path.split('?')[1]).get('cancelOnDisconnect')==='1'));
          assert.ok(reads[1].endsWith('after=2')&&reads[2].endsWith('after=2')&&reads[3].endsWith('after=2'));
          assert.equal($('error-message').textContent,'');
        })()""")

    def test_event_poll_retries_are_bounded_and_abort_releases_delay(self):
        self.run_case(r"""(async()=>{
          const abort=new AbortController();let calls=0;
          fetch=async()=>{calls++;throw new TypeError('offline');};
          const reading=poll('A',0,abort.signal);await settle();
          for(let i=0;i<4;i++){flushTimers();await settle();}
          await reading;assert.equal(calls,5);assert.equal(timers.size,0);
          assert.match($('error-message').textContent,/앱 연결/);
          calls=0;const next=new AbortController(),pending=poll('A',0,next.signal);await settle();
          assert.equal(timers.size,1);next.abort();await pending;
          assert.equal(calls,1);assert.equal(timers.size,0);
        })()""")

    def test_event_poll_retries_truncated_success_body_but_not_invalid_json_or_auth(self):
        self.run_case(r"""(async()=>{
          const abort=new AbortController();let calls=0;
          fetch=async()=>{if(++calls===1)return {ok:true,status:200,json:async()=>{throw new TypeError('body stream reset');}};
            abort.abort();return {ok:true,json:async()=>({events:[]})};};
          const reading=poll('A',0,abort.signal);await settle();assert.equal(timers.size,1);
          flushTimers();await reading;assert.equal(calls,2);
          for(const [ok,status,Failure] of [[true,200,SyntaxError],[false,403,TypeError]]){
            calls=0;fetch=async()=>{calls++;return {ok,status,json:async()=>{throw new Failure('bad response');}};};
            await poll('A',0,new AbortController().signal);assert.equal(calls,1);assert.equal(timers.size,0);
          }
        })()""")

    def test_event_poll_does_not_retry_auth_missing_session_or_render_failures(self):
        self.run_case(r"""(async()=>{
          for(const status of [400,401,403,404,409,410]){
            let calls=0;fetch=async()=>{calls++;return {ok:false,status,json:async()=>({error:'request rejected'})};};
            await poll('A',0,new AbortController().signal);assert.equal(calls,1);assert.equal(timers.size,0);
          }
          let calls=0;fetch=async()=>{calls++;return {ok:true,json:async()=>({events:[{seq:1}]})};};
          handleEvent=()=>{throw new TypeError('render failure');};
          await poll('A',0,new AbortController().signal);assert.equal(calls,1);assert.equal(timers.size,0);
          assert.match($('error-message').textContent,/render failure/);
        })()""")

    def test_slow_cancel_is_immediate_deduplicated_and_allows_other_cancels(self):
        self.run_case(r"""(async()=>{
          const queue=[{id:'q1',text:'첫 요청',state:'queued'},{id:'q2',text:'둘째 요청',state:'queued'}];
          const state={revision:1,queue,schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const first=$('inline-queue-list').children[0],second=$('inline-queue-list').children[1],remove=first.children[2];
          active.state='question';WorkspaceWorkflow.render();assert.equal($('inline-queue-list').children[0],first);assert.equal(first.children[2],remove);
          $('prompt').value='보존할 초안';attachments=['C:/keep.txt'];
          const calls=[],resolve=[];api=(path,body)=>{calls.push(body);return new Promise(done=>resolve.push(done));};
          const a=remove.onclick();assert.equal(first.children[1].textContent,'삭제 중…');assert.equal(remove.disabled,true);
          await remove.onclick();assert.equal(calls.length,1);assert.equal(second.children[2].disabled,false);
          const b=second.children[2].onclick();assert.equal(calls.length,2);
          resolve[1]({...state,revision:3,queue:[]});await b;
          resolve[0]({...state,revision:2,queue:[queue[1]]});await a;
          assert.equal($('inline-queue-list').children.length,0);
          assert.equal($('prompt').value,'보존할 초안');assert.deepEqual([...attachments],['C:/keep.txt']);
        })()""", ("workflow",))

    def test_cancel_failure_restores_row_and_retry_without_consuming_draft(self):
        self.run_case(r"""(async()=>{
          const state={revision:1,queue:[{id:'q1',text:'남겨야 할 요청',state:'queued'}],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();$('prompt').value='초안';
          const row=$('inline-queue-list').children[0];api=async()=>{throw Error('연결 오류');};
          await row.children[2].onclick();assert.equal(row.children[2].disabled,false);assert.equal(row.children[1].textContent,'지금 반영');
          assert.equal($('prompt').value,'초안');assert.equal($('inline-queue-list').children[0],row);
          api=async()=>({...state,revision:2,queue:[]});await row.children[2].onclick();assert.equal($('inline-queue').hidden,true);
        })()""", ("workflow",))

    def test_composer_keeps_send_and_shows_apply_only_for_busy_draft(self):
        self.run_case(r"""(async()=>{
          const state={revision:1,queue:[],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();setStatus('running');
          assert.equal($('send').hidden,false);assert.equal($('send').disabled,false);
          assert.equal($('followup-now').hidden,true);
          $('prompt').value='추가 요청';emit($('prompt'),'input');
          assert.equal($('followup-now').hidden,false);
          let calls=[];api=async(path,body)=>{calls.push(body);return {...state,revision:2};};
          await submit();assert.equal(calls[0].action,'enqueue');
          assert.equal($('prompt').value,'');assert.equal($('followup-now').hidden,true);
          active.state='idle';$('prompt').value='다음 질문';WorkspaceWorkflow.render();
          assert.equal($('followup-now').hidden,true);
          active.state='running';$('prompt').value='   ';emit($('prompt'),'input');
          assert.equal($('followup-now').hidden,true);
        })()""", ("workflow",))

    def test_apply_now_keeps_local_commands_and_unreported_goals_out_of_work_queue(self):
        self.run_case(r"""(async()=>{
          active.connection={connected:true,reported:{commands:true},slashCommands:[]};
          const state={revision:1,queue:[],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();setStatus('running');
          const pane=document.body.querySelector('.ax-chat-tools');
          attachments=['C:/fixture/A/keep.csv'];
          $('prompt').setSelectionRange=(start,end)=>assert.deepEqual([start,end],[0,0]);
          for(const text of ['/goal 누락 확인','/autocompact 500k','/fast on','/status','/invisible A\u200bB','/btw 따로 질문']){
            const calls=[];
            api=async(path,body)=>{calls.push({path,body});return {id:active.id,sources:[]};};
            $('prompt').value=text;emit($('prompt'),'input');
            const button=$('followup-now');
            assert.equal(button.hidden,false);assert.equal(button.disabled,false);
            await button.onclick();await settle();
            if(text.startsWith('/fast')){
              assert.deepEqual(calls,[]);
              assert.equal(pane.hidden,true);
              assert.equal($('prompt').value,text);
              assert.deepEqual(attachments,['C:/fixture/A/keep.csv']);
              continue;
            }
            if(text.startsWith('/btw')){
              assert.deepEqual(calls,[{path:'/api/session/side-question',body:{id:active.id,action:'sources'}}]);
              assert.equal(pane.querySelector('textarea').value,'따로 질문');
            }else{
              assert.deepEqual(calls,[],text);
              if(text.startsWith('/invisible'))assert.match(flatText(pane),/U\+200B/);
              else assert.ok(flatText(pane).includes(text.split(' ')[0]));
            }
            assert.equal(pane.hidden,false);assert.equal($('prompt').value,text==='/status'?'':text);
            assert.deepEqual(attachments,['C:/fixture/A/keep.csv']);
            WorkspaceChatTools.close();
          }
        })()""", ("chat-tools", "workflow"))

    def test_apply_now_still_steers_reported_goals_and_regular_requests(self):
        self.run_case(r"""(async()=>{
          active.connection={connected:true,reported:{commands:true},slashCommands:[{name:'goal'},'/autocompact']};
          const state={revision:1,queue:[],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();setStatus('running');
          for(const text of ['/goal 누락 확인','/autocompact','이어서 확인해 줘']){
            const calls=[];
            api=async(path,body)=>{calls.push({path,body});return state;};
            $('prompt').value=text;attachments=['C:/fixture/A/input.csv'];emit($('prompt'),'input');
            assert.equal($('followup-now').disabled,false);
            await $('followup-now').onclick();
            assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/dispatch');
            const body=calls[0].body;
            assert.equal(body.action,'steer');assert.equal(body.id,active.id);assert.equal(body.text,text);
            assert.deepEqual(body.attachments,['C:/fixture/A/input.csv']);
            assert.equal($('prompt').value,'');assert.equal(attachments.length,0);
          }
        })()""", ("chat-tools", "workflow"))

    def test_apply_now_routes_mcp_locally_and_ignores_click_after_completion(self):
        self.run_case(r"""(async()=>{
          api=async()=>({revision:1,queue:[],schedules:[],steer:{supported:true}});
          await WorkspaceWorkflow.refresh();setStatus('running');
          const calls=[],commands=[],button=$('followup-now');
          api=async path=>{calls.push(path);return {};};
          globalThis.WorkspaceCustomizations={handleCommand:async text=>commands.push(text)};
          $('prompt').value='/mcp';emit($('prompt'),'input');
          await button.onclick();
          assert.deepEqual(commands,['/mcp']);assert.deepEqual(calls,[]);

          $('prompt').value='보관할 요청';attachments=['draft.csv'];emit($('prompt'),'input');
          assert.equal(button.hidden,false);assert.equal(button.disabled,false);
          const click=button.onclick;
          active.state='done';setStatus('done');
          await click();
          assert.deepEqual(calls,[]);assert.equal($('prompt').value,'보관할 요청');
          assert.deepEqual(attachments,['draft.csv']);
        })()""", ("chat-tools", "workflow"))

    def test_followup_idempotency_retry_preserves_draft_and_action_semantics(self):
        self.run_case(r"""(async()=>{
          const state={revision:1,queue:[],schedules:[],steer:{supported:true,mode:'interrupt_resume',reason:'현재 요청을 중지한 뒤 같은 대화에서 이어갑니다.'}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          assert.match($('followup-now').title,/중지/);assert.equal($('followup-now').disabled,false);
          $('prompt').value='후속 질문';attachments=['C:/A/data.csv'];let calls=[];
          api=async(path,body)=>{calls.push(body);throw Error('응답 확인 실패');};
          await WorkspaceWorkflow.send('enqueue');assert.equal($('prompt').value,'후속 질문');assert.equal(attachments.length,1);
          api=async(path,body)=>{calls.push(body);return {...state,revision:2,queue:[{id:'q1',text:body.text,attachments:body.attachments,state:'queued'}]};};
          await WorkspaceWorkflow.send('enqueue');assert.equal(calls[0].clientRequestId,calls[1].clientRequestId);
          assert.equal(calls[1].action,'enqueue');assert.equal($('prompt').value,'');assert.equal(attachments.length,0);
        })()""", ("workflow",))

    def test_inline_queue_apply_keeps_draft_and_saved_attachment(self):
        self.run_case(r"""(async()=>{
          const row={id:'saved',text:'저장된 요청',attachments:['saved.csv'],state:'queued',editRevision:3};
          const state={revision:1,queue:[row],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const button=$('inline-queue-list').children[0].children[1];
          assert.equal(button.textContent,'지금 반영');assert.equal(button.disabled,false);
          $('prompt').value='아직 작성 중';attachments=['draft.csv'];
          let body;api=async(path,value)=>{body=value;return {...state,revision:2,applyingId:'saved'};};
          await button.onclick();
          assert.equal(body.action,'apply_now');assert.equal(body.requestId,'saved');assert.equal(body.editRevision,3);
          assert.ok(body.clientRequestId);assert.equal(body.text,undefined);assert.equal(body.attachments,undefined);
          assert.equal($('prompt').value,'아직 작성 중');assert.equal(attachments[0],'draft.csv');
          const waiting=$('inline-queue-list').children[0].children[1];
          assert.equal(waiting.textContent,'전환 중…');assert.equal(waiting.disabled,true);
        })()""", ("workflow",))

    def test_inline_delete_and_drag_preserve_other_requests_and_draft(self):
        self.run_case(r"""(async()=>{
          const queue=Array.from({length:5},(_,i)=>({id:'q'+i,text:'요청 '+i,state:'queued'}));
          let state={revision:1,queue,schedules:[],steer:{supported:true}},calls=[];
          api=async(path,body)=>{if(body)calls.push(body);return state;};
          $('prompt').value='작성 중';attachments=['draft.csv'];await WorkspaceWorkflow.refresh();
          let rows=$('inline-queue-list').children;
          rows[0].ondragstart({target:rows[0].children[3],dataTransfer:{setData(){}}});
          await rows[2].ondrop({preventDefault(){}});
          assert.equal(calls[0].action,'reorder');assert.equal(JSON.stringify(calls[0].order),JSON.stringify(['q1','q2','q0','q3','q4']));
          rows=$('inline-queue-list').children;await rows[1].children[2].onclick();
          assert.equal(calls[1].action,'cancel');assert.equal(calls[1].requestId,'q1');
          assert.equal($('prompt').value,'작성 중');assert.equal(attachments[0],'draft.csv');assert.equal(queue.length,5);
          rows=$('inline-queue-list').children;rows[0].ondragstart({target:rows[0].children[3],dataTransfer:{setData(){}}});
          active={id:'B',state:'idle',trusted:true};selectionGeneration++;WorkspaceWorkflow.contextChanged();
          rows[1].ondrop({preventDefault(){}});assert.equal(calls.length,2);
        })()""", ("workflow",))

    def test_queue_drag_is_handle_only_and_ignores_unrelated_revision(self):
        self.run_case(r"""(async()=>{
          let state={revision:1,queue:[{id:'a',text:'a',state:'queued'},{id:'b',text:'b',state:'queued'}],schedules:[]},calls=[];
          api=async(path,body)=>{if(body)calls.push(body);return state;};await WorkspaceWorkflow.refresh();
          let rows=$('inline-queue-list').children,prevented=0;
          assert.equal(rows[0].draggable,false);assert.equal(rows[0].children[3].draggable,true);
          for(const target of [rows[0],rows[0].children[1],rows[0].children[2]])rows[0].ondragstart({target,preventDefault(){prevented++;}});
          assert.equal(prevented,3);await rows[1].ondrop({preventDefault(){}});assert.equal(calls.length,0);
          rows[0].ondragstart({target:rows[0].children[3],dataTransfer:{setData(){}}});
          state={...state,revision:2};await WorkspaceWorkflow.refresh();
          await rows[1].ondrop({preventDefault(){}});assert.equal(calls.length,1);assert.equal(JSON.stringify(calls[0].order),JSON.stringify(['b','a']));
          rows[0].ondragstart({target:rows[0].children[3],dataTransfer:{setData(){}}});
          state={...state,revision:3,queue:[state.queue[0]]};await WorkspaceWorkflow.refresh();
          await rows[0].ondrop({preventDefault(){}});assert.equal(calls.length,1);
        })()""", ("workflow",))

    def test_inline_queue_limits_rows_and_hides_on_context_switch(self):
        self.run_case(r"""(async()=>{
          const queue=Array.from({length:5},(_,i)=>({id:'q'+i,text:'요청 '+i,state:'queued'}));
          api=async()=>({revision:1,queue,schedules:[],steer:{supported:true}});
          $('prompt').value='보존할 초안';attachments=['draft.txt'];
          await WorkspaceWorkflow.refresh();
          assert.equal($('inline-queue').hidden,false);
          assert.equal($('inline-queue-list').children.length,3);
          assert.equal($('inline-queue-more').textContent,'2개 더 보기');
          assert.equal($('queue-list').children.length,0);
          $('inline-queue-more').onclick();
          assert.equal($('workflow-dialog').open,true);
          assert.equal($('queue-list').children.length,5);
          assert.equal($('prompt').value,'보존할 초안');assert.equal(attachments[0],'draft.txt');
          const old=$('inline-queue-list').children[0].children[1];
          active={id:'B',state:'idle',trusted:true};selectionGeneration++;WorkspaceWorkflow.contextChanged();
          let calls=0;api=async()=>{calls++;};old.onclick();
          assert.equal(calls,0);assert.equal($('inline-queue').hidden,true);
          assert.equal($('inline-queue-list').children.length,0);
        })()""", ("workflow",))

    def test_hidden_large_workflow_is_lazy_and_visible_schedules_are_reused(self):
        self.run_case(r"""(async()=>{
          const queue=Array.from({length:100},(_,i)=>({id:'q'+i,text:'요청 '+i,state:'queued'}));
          const schedules=Array.from({length:100},(_,i)=>({id:'s'+i,text:'예약 '+i,kind:'daily',time:'09:00',enabled:true,nextRunAt:2000000000}));
          api=async()=>({revision:1,queue,schedules,steer:{supported:true}});
          $('prompt').value='작성 중 초안';await WorkspaceWorkflow.refresh();
          const inline=$('inline-queue-list').children[0],remove=inline.children[2];
          for(let i=0;i<100;i++){active.state=i%2?'running':'question';WorkspaceWorkflow.render();}
          assert.equal($('queue-list').children.length,0);assert.equal($('schedule-list').children.length,0);
          assert.equal($('inline-queue-list').children.length,3);assert.equal(inline.children[2],remove);
          $('workflow-open').onclick();
          assert.equal($('queue-list').children.length,100);assert.equal($('schedule-list').children.length,100);
          const schedule=$('schedule-list').children[0];
          for(let i=0;i<100;i++)WorkspaceWorkflow.render();
          assert.equal($('schedule-list').children[0],schedule);
          $('workflow-dialog').close();emit($('workflow-dialog'),'close');
          assert.equal($('queue-list').children.length,0);assert.equal($('schedule-list').children.length,0);
          assert.equal($('prompt').value,'작성 중 초안');assert.equal(inline.children[2],remove);
        })()""", ("workflow",))

    def test_detail_queue_buttons_survive_status_refresh_and_removed_row_is_inert(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          const state={revision:1,queue:[{id:'held',text:'사용자 요청',state:'queued'}],schedules:[],steer:{supported:true}};
          let calls=0;api=async()=>{calls++;return state;};await WorkspaceWorkflow.refresh();
          const row=$('queue-list').children[0],buttons=[...row.children.at(-1).children];
          active.state='question';WorkspaceWorkflow.render();
          assert.equal($('queue-list').children[0],row);
          for(let i=0;i<buttons.length;i++)assert.equal(row.children.at(-1).children[i],buttons[i]);
          state.revision++;state.queue=[];await WorkspaceWorkflow.refresh();const previous=calls;
          for(const button of buttons)await button.onclick();
          assert.equal(calls,previous);assert.equal($('request-editor-dialog').open||false,false);
        })()""", ("workflow",))

    def test_saved_queue_now_uses_saved_id_revision_without_consuming_composer(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          const row={id:'saved',text:'저장된 요청',attachments:['saved.csv'],state:'queued',editRevision:3};
          const state={revision:1,queue:[row],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const button=$('queue-list').children[0].children.at(-1).children[0];
          assert.equal(button.textContent,'지금 반영');assert.equal(button.disabled,false);
          $('prompt').value='아직 작성 중';attachments=['draft.csv'];
          let body;api=async(path,value)=>{body=value;return {...state,revision:2,applyingId:'saved'};};
          await button.onclick();
          assert.equal(body.action,'apply_now');assert.equal(body.requestId,'saved');assert.equal(body.editRevision,3);
          assert.ok(body.clientRequestId);assert.equal(body.text,undefined);assert.equal(body.attachments,undefined);
          assert.equal($('prompt').value,'아직 작성 중');assert.equal(attachments[0],'draft.csv');
          const waiting=$('queue-list').children[0].children.at(-1).children[0];
          assert.equal(waiting.textContent,'전환 중…');assert.equal(waiting.disabled,true);
        })()""", ("workflow",))

    def test_rapid_apply_waits_for_cli_activity_without_losing_queue_or_draft(self):
        self.run_case(r"""(async()=>{
          const queue=[{id:'first',text:'첫 요청',state:'queued'},
                       {id:'second',text:'다음 요청',state:'queued'}];
          let state={revision:1,queue,schedules:[],steer:{supported:true}};
          let calls=[];api=async(path,body)=>{if(body){calls.push(body);state={...state,revision:2,applyingId:'first',applyingPhase:'waiting_activity'};}return state;};
          await WorkspaceWorkflow.refresh();$('prompt').value='작성 중 초안';attachments=['draft.csv'];
          const first=$('inline-queue-list').children[0].children[1];
          const second=$('inline-queue-list').children[1].children[1];
          await first.onclick();await second.onclick();await first.onclick();
          assert.equal(calls.length,1);assert.equal(calls[0].requestId,'first');
          assert.equal(first.textContent,'접수 확인 중…');assert.equal(first.disabled,true);
          assert.match(first.title,/접수를 확인/);assert.equal(second.disabled,true);
          assert.equal($('inline-queue-list').children.length,2);
          assert.equal($('prompt').value,'작성 중 초안');assert.deepEqual(attachments,['draft.csv']);
          // The stop phase can change without a durable queue revision.
          state={...state,applyingPhase:'interrupting'};await WorkspaceWorkflow.refresh();
          assert.equal($('inline-queue-list').children[0].children[1],first);
          assert.equal(first.textContent,'전환 중…');assert.equal(first.disabled,true);
          state={...state,revision:3,applyingId:null,applyingPhase:null,queue:[queue[1]]};
          await WorkspaceWorkflow.refresh();assert.equal(second.disabled,false);
          assert.equal($('prompt').value,'작성 중 초안');assert.deepEqual(attachments,['draft.csv']);
        })()""", ("workflow",))

    def test_saved_queue_now_lost_reply_retry_reuses_receipt_and_ignores_double_click(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          const row={id:'saved',text:'요청',state:'queued',editRevision:0};
          const state={revision:1,queue:[row],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const button=()=> $('queue-list').children[0].children.at(-1).children[0];
          let calls=[],reject;api=async(path,body)=>{if(!body)return state;calls.push(body);return new Promise((yes,no)=>reject=no);};
          const oldButton=button(),first=oldButton.onclick();await oldButton.onclick();assert.equal(calls.length,1);
          reject(Error('reply lost'));await first;
          api=async(path,body)=>{if(!body)return state;calls.push(body);return {...state,revision:2,alreadyApplied:true};};
          await button().onclick();assert.equal(calls.length,2);assert.equal(calls[0].clientRequestId,calls[1].clientRequestId);
          assert.match($('toast').textContent,/이미 접수/);
        })()""", ("workflow",))

    def test_saved_queue_now_idle_demo_and_uncertain_stop_capabilities(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          const row={id:'saved',text:'요청',state:'queued'};
          let state={revision:1,queue:[row],schedules:[],steer:{supported:false}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const button=()=> $('queue-list').children[0].children.at(-1).children[0];
          assert.equal(button().disabled,true);active.state='done';WorkspaceWorkflow.render();
          assert.equal(button().textContent,'지금 실행');assert.equal(button().disabled,false);
          state={...state,revision:2,queue:[row,{id:'unknown',text:'확인',state:'needs_review'}]};await WorkspaceWorkflow.refresh();
          assert.equal(button().disabled,true);
          state={...state,revision:3,queue:[row]};await WorkspaceWorkflow.refresh();
          WorkspaceStop={blocked:()=>true};WorkspaceWorkflow.render();assert.equal(button().disabled,true);
        })()""", ("workflow",))

    def test_saved_queue_old_task_button_and_ack_cannot_change_new_task(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          const state={revision:1,queue:[{id:'saved',text:'요청',state:'queued'}],schedules:[],steer:{supported:true}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const button=$('queue-list').children[0].children.at(-1).children[0];
          let calls=0,reply;api=async()=>{calls++;return new Promise(resolve=>reply=resolve);};
          const pending=button.onclick();active={id:'B',title:'B',state:'idle',trusted:true};selectionGeneration++;
          $('prompt').value='B 작성 중';await button.onclick();assert.equal(calls,1);
          reply({...state,revision:2,applyingId:'saved'});await pending;
          assert.equal($('prompt').value,'B 작성 중');assert.equal($('send').disabled,false);
        })()""", ("workflow",))

    def test_duplicate_click_and_old_session_ack_cannot_clear_new_task(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='A 질문';attachments=['A.csv'];saveDraft();let reply,calls=0;
          api=()=>{calls++;return new Promise(resolve=>reply=resolve);};
          const first=WorkspaceWorkflow.send('enqueue');await WorkspaceWorkflow.send('enqueue');assert.equal(calls,1);
          active={id:'B',title:'B',state:'idle',trusted:true};selectionGeneration++;$('prompt').value='B 질문';attachments=['B.csv'];
          reply({queue:[],schedules:[],revision:2});await first;
          assert.equal($('prompt').value,'B 질문');assert.equal(attachments[0],'B.csv');assert.equal($('send').disabled,false);
        })()""", ("workflow",))

    def test_weekly_editor_sends_local_time_and_exact_weekdays(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='월간 보고';attachments=['data.csv'];WorkspaceWorkflow.openEditor('schedule');
          $('schedule-kind').value='weekly';$('schedule-time').value='09:30';
          const days=$('schedule-weekday-options').children;days[0].children[0].checked=false;days[2].children[0].checked=true;days[4].children[0].checked=true;
          let call;api=async(path,body)=>{call=body;return {queue:[],schedules:[],revision:1};};
          await WorkspaceWorkflow.saveEditor({preventDefault(){}});
          assert.equal(call.action,'schedule');assert.equal(call.schedule.kind,'weekly');assert.equal(call.schedule.time,'09:30');
          assert.equal(JSON.stringify(call.schedule.weekdays),'[2,4]');assert.equal(call.attachments[0],'data.csv');assert.ok(call.clientRequestId);
          assert.equal($('request-editor-dialog').open,false);assert.equal($('prompt').value,'월간 보고');
        })()""", ("workflow",))

    def test_stale_editor_or_invalid_once_cannot_schedule(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='예약';WorkspaceWorkflow.openEditor('schedule');$('schedule-at').value='2000-01-01T09:00';let calls=0;api=async()=>{calls++;};
          await WorkspaceWorkflow.saveEditor({preventDefault(){}});assert.equal(calls,0);assert.match($('request-editor-error').textContent,/앞으로/);
          active={id:'B',title:'B',state:'idle'};selectionGeneration++;$('schedule-at').value='2099-01-01T09:00';
          await WorkspaceWorkflow.saveEditor({preventDefault(){}});assert.equal(calls,0);
        })()""", ("workflow",))

    def test_dispatch_editors_reject_local_commands_and_require_live_goal_support(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='작성 중 업무';attachments=['draft.csv'];
          const cases=[
            ['schedule',null,'schedule'],
            ['schedule',{id:'s1',text:'이전 예약',kind:'daily',time:'09:00',attachments:['saved.csv']},'schedule_update'],
            ['queue',{id:'q1',text:'대기 요청',attachments:['saved.csv']},'update']
          ];
          for(const [kind,item,action] of cases){
            const calls=[];
            api=async(path,body)=>{calls.push({path,body});return {queue:[],schedules:[]};};
            WorkspaceWorkflow.openEditor(kind,item);
            if(kind==='schedule')$('schedule-kind').value='daily';
            const input=$('request-editor-text'),error=$('request-editor-error'),dialog=$('request-editor-dialog');
            active.connection={connected:true,reported:{commands:true},slashCommands:[]};
            const goal='/goal 누락 확인';
            for(const text of ['/invisible A\u200bB','/btw 따로 질문','/mcp',goal]){
              input.value=text;error.textContent='';
              await WorkspaceWorkflow.saveEditor({preventDefault(){}});
              assert.deepEqual(calls,[],text);assert.equal(dialog.open,true);
              assert.equal(input.value,text);assert.ok(error.textContent.trim());
              assert.equal(document.body.querySelector('.ax-chat-tools').hidden,true);
            }
            active.connection={connected:false,reported:{commands:true},slashCommands:['goal']};
            input.value=goal;error.textContent='';
            await WorkspaceWorkflow.saveEditor({preventDefault(){}});
            assert.deepEqual(calls,[]);assert.equal(dialog.open,true);assert.ok(error.textContent.trim());
            active.connection.connected=true;
            await WorkspaceWorkflow.saveEditor({preventDefault(){}});
            assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/dispatch');
            const body=calls[0].body;
            assert.equal(body.action,action);assert.equal(body.requestId,item?.id);
            assert.equal(body.text,goal);assert.deepEqual(body.attachments,item?.attachments||attachments);
            assert.equal(dialog.open,false);assert.equal($('prompt').value,'작성 중 업무');
            assert.deepEqual(attachments,['draft.csv']);
          }
        })()""", ("chat-tools", "workflow"))

    def test_effort_command_cannot_be_saved_as_new_or_edited_scheduled_or_queued_prompt(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='작성 중 업무';attachments=['data.csv'];let calls=0;api=async()=>{calls++;};
          for(const [kind,item] of [['schedule',null],['schedule',{id:'s1',text:'이전 예약',kind:'daily',time:'09:00',attachments:['saved.csv']}],['queue',{id:'q1',text:'이전 요청',attachments:['saved.csv']}]]){
            WorkspaceWorkflow.openEditor(kind,item);$('request-editor-text').value='  /effort high  ';
            await WorkspaceWorkflow.saveEditor({preventDefault(){}});
            assert.equal(calls,0);assert.equal($('request-editor-dialog').open,true);
            assert.equal($('request-editor-text').value,'  /effort high  ');assert.match($('request-editor-error').textContent,/Effort를 변경/);
            assert.equal($('prompt').value,'작성 중 업무');assert.equal(attachments[0],'data.csv');
            assert.match($('request-editor-files').textContent,item?/saved.csv/:/data.csv/);
          }
        })()""", ("workflow",))

    def test_busy_ctrl_enter_queues_but_effort_keeps_its_control_semantics(self):
        self.run_case(r"""(async()=>{
          let calls=[];api=async(path,body)=>{calls.push({path,body});return {queue:[],schedules:[],revision:1};};
          $('prompt').value='/effort high';await submit();assert.equal(calls.length,0);assert.equal($('prompt').value,'/effort high');
          $('prompt').value='후속 질문';await submit();assert.equal(calls.length,1);assert.equal(calls[0].path,'/api/dispatch');assert.equal(calls[0].body.action,'enqueue');
        })()""", ("workflow",))

    def test_queued_user_event_is_added_only_once(self):
        self.run_case(r"""
          const event={type:'queued_user',data:{requestId:'q1',text:'후속 질문',files:['data.csv']}};
          handleEvent(event);handleEvent(event);assert.equal(active.messages.length,1);
          assert.equal($('conversation').children.filter(node=>node.classList.contains('user')).length,1);
        """)

    def test_queued_confirmation_distinguishes_autorun_from_paused_and_uncertain_work(self):
        self.run_case(r"""(async()=>{
          let revision=0;
          for(const [extra,expected] of [
            [{},/정상 완료되면 순서대로 자동 실행/],
            [{paused:true,reason:'stopped'},/일시 정지.*이어 실행/],
            [{warning:'대기 상태 확인 필요'},/실행 상태.*안내/],
            [{queue:[{id:'uncertain',text:'확인할 요청',state:'needs_review'}]},/전송 확인/]
          ]) {
            $('prompt').value='후속 요청';attachments=['C:/followup.csv'];
            api=async()=>({revision:++revision,queue:[{id:'q1',text:'후속 요청',state:'queued'}],schedules:[],...extra});
            await WorkspaceWorkflow.send('enqueue');
            assert.match($('toast').textContent,expected);
            if(Object.keys(extra).length)assert.doesNotMatch($('toast').textContent,/자동 실행/);
            assert.equal($('prompt').value,'');assert.deepEqual(attachments,[]);
          }
        })()""", ("workflow",))

    def test_queue_rows_explain_autorun_approval_wait_and_pause_without_resuming(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          let revision=0,writes=0,paused=false;
          api=async(path,body)=>{if(body)writes++;return {revision:++revision,paused,queue:[{id:'q1',text:'후속 요청',state:'queued'}],schedules:[]};};
          await WorkspaceWorkflow.refresh();
          assert.match(flatText($('queue-list')),/정상 완료 후 자동 실행/);
          assert.equal($('workflow-resume').hidden,true);
          assert.match($('workflow-policy').textContent,/오류·중지·연결 종료/);
          for(const state of ['approval','question']) {
            active.state=state;WorkspaceWorkflow.render();
            assert.match(flatText($('queue-list')),/응답 대기/);
            assert.equal($('workflow-resume').hidden,true);
          }
          active.state='done';paused=true;await WorkspaceWorkflow.refresh();
          assert.match(flatText($('queue-list')),/일시 정지/);
          assert.equal($('workflow-resume').hidden,false);assert.equal(writes,0);
        })()""", ("workflow",))

    def test_workflow_cannot_resume_or_submit_while_stop_is_unconfirmed(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          active.state='stopping';let writes=0;
          globalThis.WorkspaceStop={blocked:()=>true};
          api=async(path,body)=>{if(body)writes++;return {revision:1,paused:true,queue:[{id:'q1',text:'남은 요청',state:'queued'}],schedules:[]};};
          await WorkspaceWorkflow.refresh();
          assert.equal($('workflow-resume').disabled,true);
          assert.match(flatText($('queue-list')),/중지 확인 중/);
          $('prompt').value='보관할 요청';attachments=['C:/keep.csv'];
          await WorkspaceWorkflow.requestResume();await WorkspaceWorkflow.send('enqueue');
          assert.equal(writes,0);assert.equal($('prompt').value,'보관할 요청');assert.deepEqual(attachments,['C:/keep.csv']);
        })()""", ("workflow",))

    def test_stop_requested_during_enqueue_does_not_promise_automatic_execution(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          $('prompt').value='후속 요청';let reply,stopping=false;
          globalThis.WorkspaceStop={blocked:()=>stopping};
          api=()=>new Promise(resolve=>reply=resolve);
          const operation=WorkspaceWorkflow.send('enqueue');
          stopping=true;active.state='stopping';
          reply({revision:1,paused:false,queue:[{id:'q1',text:'후속 요청',state:'queued'}],schedules:[]});
          await operation;
          assert.match($('toast').textContent,/중지 상태/);assert.doesNotMatch($('toast').textContent,/자동 실행/);
          assert.match(flatText($('queue-list')),/중지 확인 중/);
        })()""", ("workflow",))

    def test_newer_pause_snapshot_overrides_stale_enqueue_confirmation(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          $('prompt').value='후속 요청';let reply;
          api=()=>new Promise(resolve=>reply=resolve);
          const operation=WorkspaceWorkflow.send('enqueue');
          const state={queue:[{id:'q1',text:'후속 요청',state:'queued'}],schedules:[]};
          api=async()=>({...state,revision:3,paused:true,reason:'stopped'});
          await WorkspaceWorkflow.refresh();
          reply({...state,revision:2,paused:false});await operation;
          assert.match($('toast').textContent,/일시 정지/);assert.doesNotMatch($('toast').textContent,/자동 실행/);
          assert.match(flatText($('queue-list')),/일시 정지/);
        })()""", ("workflow",))

    def test_reorder_only_sends_queued_rows_and_uncertain_delivery_requires_review(self):
        self.run_case(r"""(async()=>{
          $('workflow-dialog').open=true;
          active.state='done';const state={revision:1,paused:true,queue:[
            {id:'uncertain',text:'확인 필요',attachments:[],state:'needs_review'},
            {id:'sending',text:'전송 중',attachments:[],state:'dispatching'},
            {id:'q1',text:'첫 대기',attachments:[],state:'queued'},
            {id:'q2',text:'둘째 대기',attachments:[],state:'queued'}],schedules:[],steer:{supported:false}};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          assert.equal($('workflow-resume').disabled,true);assert.match($('workflow-paused').textContent,/전송 여부/);
          const uncertain=$('queue-list').children[0].querySelector('.workflow-row-actions');
          assert.equal(uncertain.children[3].disabled,true);assert.equal(uncertain.children[4].textContent,'대기에서 제거');
          let call;api=async(path,body)=>{call=body;return {...state,revision:2};};
          $('queue-list').children[2].querySelector('.workflow-row-actions').children[2].onclick();await settle();
          assert.equal(call.action,'reorder');assert.equal(JSON.stringify(call.order),'["q2","q1"]');
        })()""", ("workflow",))

    def test_unsupported_now_preserves_text_and_ime_never_enqueues(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=async()=>{calls++;return {revision:1,queue:[],schedules:[],steer:{supported:false,reason:'체험 모드'}};};
          await WorkspaceWorkflow.refresh();calls=0;$('prompt').value='유지할 질문';
          await WorkspaceWorkflow.send('steer');assert.equal(calls,0);assert.equal($('prompt').value,'유지할 질문');
          $('prompt').oncompositionstart();$('prompt').onkeydown({key:'Enter',ctrlKey:true,preventDefault(){}});await settle();
          assert.equal(calls,0);assert.equal($('prompt').value,'유지할 질문');
        })()""", ("workflow","composer"))

    def test_outdated_dispatch_response_does_not_relabel_new_task(self):
        self.run_case(r"""(async()=>{
          let reply;api=()=>new Promise(resolve=>reply=resolve);const pending=WorkspaceWorkflow.refresh();
          WorkspaceWorkflow.contextChanged();active={id:'B',title:'업무 B',workspace:'D:/B',state:'done',trusted:true};selectionGeneration++;
          WorkspaceWorkflow.render();reply({queue:[{id:'A-only',text:'A 요청',state:'queued'}],schedules:[],revision:50});await pending;
          assert.match($('workflow-context').textContent,/업무 B/);assert.equal($('queue-list').children.length,0);
        })()""", ("workflow",))

    def test_dropping_copies_reports_failures_without_losing_draft_or_original(self):
        self.run_case(r"""(async()=>{
          api=async()=>({ok:true});
          $('prompt').value='입력 유지';attachments=['C:/original.csv'];fetch=async()=>({ok:false,json:async()=>({error:'저장 한도'})});
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'copy.txt',size:2}]}});
          assert.equal($('prompt').value,'입력 유지');assert.equal(JSON.stringify(attachments),'["C:/original.csv"]');
          assert.equal(WorkspaceAttachments.isUploading(),false);assert.match($('toast').textContent,/저장 한도/);
        })()""", ("attachments",))

    def test_supported_executable_and_archives_are_preflighted_and_sent_as_original_file_bodies(self):
        self.run_case(r"""(async()=>{
          boot.attachmentPolicy={extensions:['.exe','.zip','.7z','.rar','.tar','.gz'],maxUploadBytes:52428800,maxAttachments:12};
          const files=['agent.EXE','자료.zip','backup.7z','samples.rar','source.tar','bundle.tar.gz'].map(name=>({name,size:20}));
          const calls=[];let prepared;
          api=async(path,data)=>{assert.equal(path,'/api/attachments/prepare');prepared=data;calls.push('prepare:'+data.name);return {ok:true,name:data.name,size:data.size};};
          fetch=async(path,options)=>{
            const file=files.find(file=>file.name===prepared.name);assert.equal(options.body,file);assert.equal(prepared.id,'A');assert.equal(prepared.size,file.size);
            assert.equal(options.headers['X-File-Name'],encodeURIComponent(file.name));calls.push('upload:'+file.name);
            return {ok:true,json:async()=>({path:'C:/managed/'+file.name,copied:true,size:file.size})};
          };
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],files,getData(){return '';}}});
          assert.equal(attachments.length,files.length);assert.equal(calls.join('|'),files.flatMap(file=>['prepare:'+file.name,'upload:'+file.name]).join('|'));
          assert.match($('toast').textContent,/6개 파일/);assert.equal(WorkspaceAttachments.isUploading(),false);
        })()""", ("attachments",))

    def test_unsupported_extension_rejected_before_upload_without_losing_earlier_success(self):
        self.run_case(r"""(async()=>{
          boot.attachmentPolicy={extensions:['.zip']};$('prompt').value='입력 유지';attachments=['C:/original.csv'];
          let prepares=0,uploads=0;api=async()=>{prepares++;return {ok:true};};
          fetch=async()=>{uploads++;return {ok:true,json:async()=>({path:'C:/managed/first.zip',copied:true})};};
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'first.zip',size:2},{name:'unsupported.unknown',size:2}]}});
          assert.equal(prepares,1);assert.equal(uploads,1);assert.equal($('prompt').value,'입력 유지');assert.equal(attachments.join('|'),'C:/original.csv|C:/managed/first.zip');
          assert.match($('toast').textContent,/unsupported\.unknown/);assert.match($('toast').textContent,/지원하지 않는 파일 형식/);assert.match($('toast').textContent,/1개 파일은 추가/);
        })()""", ("attachments",))

    def test_preflight_rejection_has_exact_error_and_never_transfers_large_file_body(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='입력 유지';attachments=['C:/original.csv'];let uploads=0;
          api=async()=>{throw Error('첨부 복사본 저장 한도를 초과했습니다.');};fetch=async()=>{uploads++;throw Error('unexpected');};
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'driver.exe',size:30*1024*1024}]}});
          assert.equal(uploads,0);assert.equal($('prompt').value,'입력 유지');assert.equal(attachments.join('|'),'C:/original.csv');
          assert.match($('toast').textContent,/첨부 복사본 저장 한도/);assert.equal(WorkspaceAttachments.isUploading(),false);
        })()""", ("attachments",))

    def test_preflight_failure_after_first_copy_preserves_partial_success(self):
        self.run_case(r"""(async()=>{
          let prepares=0,uploads=0;api=async()=>{if(++prepares===2)throw Error('선택한 업무가 종료되었습니다.');return {ok:true};};
          fetch=async()=>{uploads++;return {ok:true,json:async()=>({path:'C:/managed/first.zip',copied:true})};};
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'first.zip',size:2},{name:'second.7z',size:2}]}});
          assert.equal(uploads,1);assert.equal(attachments.join('|'),'C:/managed/first.zip');assert.match($('toast').textContent,/업무가 종료/);assert.match($('toast').textContent,/1개 파일은 추가/);
        })()""", ("attachments",))

    def test_lost_upload_connection_is_localized_and_not_retried(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='입력 유지';attachments=['C:/original.csv'];let uploads=0;api=async()=>({ok:true});
          fetch=async()=>{uploads++;throw new TypeError('Failed to fetch');};
          await WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'driver.exe',size:30*1024*1024}]}});
          assert.equal(uploads,1);assert.equal($('prompt').value,'입력 유지');assert.equal(attachments.join('|'),'C:/original.csv');assert.equal(WorkspaceAttachments.isUploading(),false);
          assert.match($('toast').textContent,/파일 전송 중 앱과 연결/);assert.match($('toast').textContent,/복사 여부를 확인하지 못/);assert.doesNotMatch($('toast').textContent,/fetch|지원하지 않는|용량/);
        })()""", ("attachments",))

    def test_closing_app_while_preparing_upload_does_not_send_file(self):
        self.run_case(r"""(async()=>{
          let resolve,uploads=0;api=()=>new Promise(done=>resolve=done);fetch=async()=>{uploads++;};
          const pending=WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files:[{name:'driver.exe',size:20}]}});
          appClosed=true;resolve({ok:true});await pending;assert.equal(uploads,0);assert.equal(attachments.length,0);assert.equal(WorkspaceAttachments.isUploading(),false);
        })()""", ("attachments",))

    def test_server_policy_size_and_count_limits_prevent_upload(self):
        self.run_case(r"""(async()=>{
          boot.attachmentPolicy={maxUploadBytes:1024*1024,maxAttachments:1};let calls=0;api=async()=>{calls++;};fetch=async()=>{calls++;};
          const drop=files=>WorkspaceAttachments.drop({preventDefault(){},dataTransfer:{types:['Files'],getData(){return '';},files}});
          await drop([{name:'large.zip',size:1024*1024+1}]);assert.match($('toast').textContent,/1MB/);
          await drop([{name:'a.exe',size:2},{name:'b.zip',size:2}]);assert.match($('toast').textContent,/1개까지/);assert.equal(calls,0);
        })()""", ("attachments",))

    def test_tray_hide_is_explicit_and_never_calls_full_quit(self):
        self.run_case(r"""(async()=>{
          boot={window:{hideSupported:true}};$('prompt').value='보존할 초안';openSettings();assert.equal($('hide-window').hidden,false);
          const calls=[];api=async(path,body)=>{calls.push(path);return {hidden:true};};await $('hide-window').onclick();
          assert.equal(JSON.stringify(calls),'["/api/window/hide"]');assert.equal(drafts.get('A').text,'보존할 초안');assert.equal(appClosed,false);
          boot.window.hideSupported=false;openSettings();assert.equal($('hide-window').hidden,true);await $('hide-window').onclick();assert.equal(calls.length,1);
        })()""")
