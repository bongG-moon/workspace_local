"""Selected response rendering and native-drag boundaries; no OS input replay."""
import subprocess
import unittest
from pathlib import Path

from tests.test_workspace_chat_scroll import HARNESS as BASE_HARNESS, SETUP
from tests.test_workspace_frontend_state import NODE

ROOT = Path(__file__).resolve().parents[1]
HARNESS = BASE_HARNESS.replace("const scenario=process.argv[3];", r"""
context.mutations=[];
context.MutationObserver=class {
  constructor(callback){this.callback=callback;this.disconnects=0;context.mutations.push(this);}
  observe(node){this.node=node;}
  disconnect(){this.disconnects++;}
};
vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'attachments.js'});
context.loadRich=()=>vm.runInContext(fs.readFileSync(process.argv[6],'utf8'),context,{filename:'rich-content.js'});
context.loadWorkflow=()=>{
  const interval=context.setInterval;context.setInterval=()=>0;
  try {vm.runInContext(fs.readFileSync(process.argv[7],'utf8'),context,{filename:'workflow.js'});}
  finally {context.setInterval=interval;}
};
const scenario=process.argv[3];
""")


@unittest.skipUnless(NODE, "Node.js is required for response input regressions")
class WorkspaceResponseInputProtectionTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), SETUP + script,
             str(ROOT / "local_app/web/rendering.js"), str(ROOT / "local_app/web/attachments.js"),
             str(ROOT / "local_app/web/rich-content.js"), str(ROOT / "local_app/web/workflow.js")],
            input=HARNESS, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_selected_final_message_keeps_nodes_until_selection_released(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'selected response'});
          const article=streaming.get('one:0'),body=article.querySelector('.message-body');
          const selected=el('span','selected response');body.append(selected);
          const selection={isCollapsed:false,anchorNode:selected,focusNode:selected};
          globalThis.getSelection=()=>selection;
          const rendered=[];
          globalThis.WorkspaceRichContent={render(node,text){rendered.push(text);node.replaceChildren(el('strong',text));node.textContent=text;return true;}};
          renderMessage({role:'assistant',messageId:'one',text:'selected response **completed**'});
          assert.equal(streaming.size,0);assert.equal(article.classList.contains('streaming'),false);
          assert.equal(body.firstChild,selected);assert.equal(body.textContent,'selected response');
          assert.deepEqual(rendered,[]);assert.equal(mutations.length,1);
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.deepEqual(rendered,['selected response **completed**']);
          assert.notEqual(body.firstChild,selected);assert.equal(mutations[0].disconnects,1);
          emit(document,'selectionchange');assert.equal(rendered.length,1);
        """)

    def test_selected_stream_retains_latest_only_and_other_messages_continue(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'start'});
          const body=streaming.get('one:0').querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          for(let i=0;i<200;i++)applyDelta({messageId:'one',text:'x'});
          applyDelta({messageId:'two',text:'other response keeps arriving'});
          assert.equal(body.textContent,'start');assert.equal(streaming.get('one:0').dataset.streamText.length,205);
          assert.equal(streaming.get('two:0').querySelector('.message-body').textContent,'other response keeps arriving');
          assert.equal(mutations.length,1);assert.equal(mutations[0].disconnects,0);
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.equal(body.textContent,'start'+'x'.repeat(200));assert.equal(mutations[0].disconnects,1);
        """)

    def test_chart_replacement_waits_and_final_supersedes_pending_chart_fragment(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'selected chart introduction'});
          const body=streaming.get('one:0').querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          const charts=[],finals=[];
          globalThis.WorkspaceRichContent={streamChart(node,text){charts.push(text);node.textContent='chart placeholder';return true;},
            render(node,text){finals.push(text);node.textContent='completed chart';return true;}};
          applyDelta({messageId:'one',text:'\n```ax-chart\n'});
          applyDelta({messageId:'one',text:'{"type":"bar"}\n```'});
          assert.deepEqual(charts,[]);assert.equal(body.textContent,'selected chart introduction');
          renderMessage({role:'assistant',messageId:'one',text:'selected chart introduction\n```ax-chart\n{"type":"bar"}\n```'});
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.equal(charts.length,0);assert.equal(finals.length,1);assert.match(finals[0],/ax-chart/);
          assert.equal(body.textContent,'completed chart');
        """)

    def test_detachment_reset_and_changed_session_retire_pending_render(self):
        self.run_case(r"""
          const selection={isCollapsed:false};globalThis.getSelection=()=>selection;let renders=0;
          function pendingBody(){const body=el('div','before','message-body');$('conversation').append(body);
            selection.anchorNode=selection.focusNode=body;
            assert.equal(WorkspaceStream.deferSelected(body,'after value',()=>renders++),true);return body;}
          let body=pendingBody();body.remove();mutations.at(-1).callback();
          selection.isCollapsed=true;emit(document,'selectionchange');assert.equal(renders,0);
          selection.isCollapsed=false;body=pendingBody();WorkspaceStream.reset();
          selection.isCollapsed=true;emit(document,'selectionchange');assert.equal(renders,0);
          selection.isCollapsed=false;body=pendingBody();active={id:'B'};
          selection.isCollapsed=true;emit(document,'selectionchange');assert.equal(renders,0);
          assert.ok(mutations.every(observer=>observer.disconnects===1));
        """)

    def test_real_chart_stream_rescans_deferred_prefix_without_losing_tail(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'selected introduction\n'});
          const body=streaming.get('one:0').querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          loadRich();
          applyDelta({messageId:'one',text:'```ax-chart\n{"type":"bar"}\n'});
          applyDelta({messageId:'one',text:'```\nlatest tail'});
          assert.equal(body.textContent,'selected introduction\n');
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.equal(body.textContent,'selected introduction\n그래프 준비 중…\nlatest tail');
          assert.doesNotMatch(body.textContent,/type|ax-chart/);
          applyDelta({messageId:'one',text:' after release'});
          assert.equal(body.textContent,'selected introduction\n그래프 준비 중…\nlatest tail after release');
        """)

    def test_interrupted_chart_preserves_selected_body_until_stop_or_error_is_displayed(self):
        self.run_case(r"""
          for(const type of ['status','error']){
            WorkspaceStream.reset();streaming.clear();$('conversation').replaceChildren();
            delete globalThis.WorkspaceRichContent;
            applyDelta({messageId:'one',text:'selected introduction\n'});
            const body=streaming.get('one:0').querySelector('.message-body');
            const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
            let reconciled='',finished='';
            globalThis.WorkspaceRichContent={
              streamChart(node,text){reconciled=text;node.textContent='chart preview';return true;},
              finishChartStream(node,text){assert.equal(reconciled,text);finished=text;node.textContent='finished chart';}
            };
            applyDelta({messageId:'one',text:'```ax-chart\n{}\n```\nlatest tail'});
            refreshInspector=()=>{};
            handleEvent({type,data:type==='status'?{state:'stopped'}:{message:'interrupted'}});
            assert.equal(streaming.size,0);assert.equal(body.textContent,'selected introduction\n');
            assert.equal(finished,'');
            selection.isCollapsed=true;emit(document,'selectionchange');
            assert.equal(body.textContent,'finished chart');assert.match(finished,/latest tail$/);
          }
        """)

    def test_snapshot_capacity_and_shrinking_display_never_keep_stale_final(self):
        self.run_case(r"""
          globalThis.getSelection=()=>({isCollapsed:false,rangeCount:1,getRangeAt:()=>({intersectsNode:()=>true})});
          const bodies=Array.from({length:6},()=>{const body=el('div','before','message-body');$('conversation').append(body);return body;});
          let renders=0;const apply=()=>renders++;
          for(let i=0;i<5;i++)assert.equal(WorkspaceStream.deferSelected(bodies[i],'x'.repeat(100000),apply),true);
          assert.equal(WorkspaceStream.deferSelected(bodies[5],'x'.repeat(100000),apply),false);
          for(let i=0;i<20;i++)assert.equal(WorkspaceStream.deferSelected(bodies[0],'y'.repeat(100000),apply),true);
          assert.equal(mutations.length,1);
          assert.equal(WorkspaceStream.deferSelected(bodies[0],'short',apply,true),false);
          assert.equal(WorkspaceStream.deferSelected(bodies[5],'x'.repeat(100000),apply),true);
          globalThis.getSelection=()=>({isCollapsed:true});emit(document,'selectionchange');
          assert.equal(renders,5);assert.equal(mutations[0].disconnects,1);
        """)

    def test_default_response_drags_cancel_but_registered_file_drag_survives(self):
        self.run_case(r"""
          const body=el('div','response','message-body');$('conversation').append(body);
          const text=el('span','select and copy'),link=el('a','link'),image=el('img');body.append(text,link,image);
          for(const target of [body,text,link,image]){
            let cancelled=0;emit($('conversation'),'dragstart',{target,preventDefault(){cancelled++;}});assert.equal(cancelled,1);
          }
          // Reading gestures may be observed, but never cancelled or captured.
          let readingCancelled=0,captured=0;
          text.setPointerCapture=()=>captured++;
          for(const name of ['pointerdown','selectstart','copy','click'])
            emit($('conversation'),name,{target:text,button:0,buttons:1,pointerId:1,pointerType:'mouse',preventDefault(){readingCancelled++;}});
          assert.equal(readingCancelled,0);assert.equal(captured,0);
          emit(document,'pointerup',{target:text,button:0,buttons:0,pointerId:1,pointerType:'mouse'});
          const file=el('button'),icon=el('span');file.append(icon);body.append(file);
          WorkspaceAttachments.makeDraggable(file,'C:/fixture/file.txt','A');
          const transfer={types:[],setData(type,value){this.types.push(type);this.value=value;},getData(){return this.value;}};
          let cancelled=0;const event={target:icon,preventDefault(){cancelled++;},dataTransfer:transfer};
          emit($('conversation'),'dragstart',event);assert.equal(cancelled,0);assert.equal(transfer.types.length,0);
          file.ondragstart(event);assert.equal(transfer.types[0],'application/x-company-workspace-file');
          const queueHandle=el('button'),taskGrip=el('button');
          for(const target of [queueHandle,taskGrip])emit($('conversation'),'dragstart',{target,preventDefault(){cancelled++;}});
          assert.equal(cancelled,2);
        """)

    def test_cross_message_and_request_record_native_drags_are_cancelled(self):
        self.run_case(r"""
          const article=el('article',null,'message assistant'),body=el('div','response','message-body');
          const label=el('div','AX Workspace','message-label'),record=el('section',null,'request-record-slot');
          const tool=el('pre','tool output','tool-detail'),code=el('code','code text');
          const link=el('a','source'),image=el('img');
          article.append(label,body);tool.append(code,link,image);record.append(tool);
          $('conversation').append(article,record);
          // A browser text drag can name the common ancestor of a multi-message
          // range rather than the .message-body containing either endpoint.
          const textNode={nodeType:3,parentElement:label,parentNode:label};
          for(const target of [article,$('conversation'),label,record,tool,code,link,image,textNode]){
            let cancelled=0;emit($('conversation'),'dragstart',{target,preventDefault(){cancelled++;}});
            assert.equal(cancelled,1);
          }
          const composer=$('composer');let outsideCancelled=0;
          emit($('conversation'),'dragstart',{target:composer,preventDefault(){outsideCancelled++;}});
          assert.equal(outsideCancelled,1);
        """)

    def test_pointer_hold_defers_before_selection_forms_and_final_wins(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'visible prefix'});
          const body=streaming.get('one:0').querySelector('.message-body');
          globalThis.getSelection=()=>({isCollapsed:true,anchorNode:body,focusNode:body});
          emit(document,'pointerdown',{target:body,button:0,buttons:1,pointerId:7,pointerType:'mouse',isPrimary:true});
          for(let i=0;i<50;i++)applyDelta({messageId:'one',text:' fragment'});
          assert.equal(body.textContent,'visible prefix');
          globalThis.WorkspaceRichContent={render(node,text){node.textContent=text;return true;}};
          renderMessage({role:'assistant',messageId:'one',text:'final response'});
          assert.equal(body.textContent,'visible prefix');
          // Releasing over another panel must finish a transcript gesture.
          emit(document,'pointerup',{target:$('prompt'),button:0,buttons:0,pointerId:7,pointerType:'mouse'});
          flushTimers();flushFrames();assert.equal(body.textContent,'final response');
          assert.equal(streaming.size,0);
        """)

    def test_document_guard_cancels_unregistered_drag_even_without_transcript_selection(self):
        self.run_case(r"""
          const body=renderMessage({role:'assistant',text:'selected text'}).querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          let cancelled=0;
          emit(document,'dragstart',{target:area,preventDefault(){cancelled++;}});
          assert.equal(cancelled,1);
          selection.isCollapsed=true;
          emit(document,'dragstart',{target:area,preventDefault(){cancelled++;}});
          assert.equal(cancelled,2);
          const file=el('button'),icon=el('span');file.append(icon);body.append(file);
          WorkspaceAttachments.makeDraggable(file,'C:/fixture/result.txt','A');
          emit(document,'dragstart',{target:icon,preventDefault(){cancelled++;}});
          assert.equal(cancelled,2);
          for(const target of [$('composer'),$('sessions'),$('requests')])
            emit(document,'dragstart',{target,preventDefault(){cancelled++;}});
          assert.equal(cancelled,5);
        """)

    def test_pointer_release_preserves_original_link_through_click_dispatch(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'visible prefix'});
          const body=streaming.get('one:0').querySelector('.message-body'),link=el('a','original link');body.append(link);
          globalThis.getSelection=()=>({isCollapsed:true});
          globalThis.WorkspaceRichContent={render(node,text){node.replaceChildren(el('p',text));node.textContent=text;return true;}};
          let clicks=0;link.onclick=()=>{assert.ok(body.contains(link));clicks++;};
          emit(document,'pointerdown',{target:link,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true});
          renderMessage({role:'assistant',messageId:'one',text:'final response'});
          assert.ok(body.contains(link));
          emit(document,'pointerup',{target:link,button:0,buttons:0,pointerId:1,pointerType:'mouse'});
          // Other observers and a duplicate release cannot shorten the dispatch
          // barrier or create multiple release timers.
          emit(document,'selectionchange');
          emit(document,'pointermove',{target:link,buttons:0,pointerId:1,pointerType:'mouse'});
          emit(document,'pointerup',{target:link,button:0,buttons:0,pointerId:1,pointerType:'mouse'});
          assert.equal(timers.size,1);assert.ok(body.contains(link));
          link.onclick();assert.equal(clicks,1);
          flushTimers();assert.equal(body.contains(link),false);assert.equal(body.textContent,'final response');
          assert.equal(timers.size,0);assert.equal(clicks,1);
        """)

    def test_cross_region_selection_cancels_drag_from_sibling_app_chrome(self):
        self.run_case(r"""
          const body=renderMessage({role:'assistant',text:'selected answer'}).querySelector('.message-body');
          const header=el('h1','Task title'),sidebar=el('span','Settings'),toolbar=el('span','Session ID');
          document.body.append(header,area,$('sessions'),toolbar);$('sessions').append(sidebar);
          const selection={isCollapsed:false,anchorNode:header,focusNode:body,rangeCount:1,
            getRangeAt:()=>({intersectsNode:node=>node===$('conversation')||node===body||node===header})};
          globalThis.getSelection=()=>selection;
          // Native selection dragstart may name its starting text node, even
          // when the range extends through a sibling transcript subtree.
          for(const source of [header,sidebar,toolbar]){
            selection.anchorNode=source;
            for(const target of [source,{nodeType:3,parentElement:source,parentNode:source}]){
              let cancelled=0;emit(document,'dragstart',{target,preventDefault(){cancelled++;}});
              assert.equal(cancelled,1,'cross-region native drag must be cancelled at its source');
            }
          }
        """)

    def test_document_wide_selection_cancels_sibling_drag_with_both_ends_outside_transcript(self):
        self.run_case(r"""
          renderMessage({role:'assistant',text:'answer between selected chrome'});
          const header=el('h1','Task title'),footer=el('span','Settings');
          document.body.append(header,area,footer);
          globalThis.getSelection=()=>({isCollapsed:false,anchorNode:header,focusNode:footer,rangeCount:1,
            getRangeAt:()=>({intersectsNode:node=>node===$('conversation')||node===header||node===footer})});
          for(const target of [header,footer]){
            let cancelled=0;emit(document,'dragstart',{target,preventDefault(){cancelled++;}});
            assert.equal(cancelled,1,'selection endpoints outside transcript must not bypass the guard');
          }
        """)

    def test_selection_remaining_in_chrome_after_task_switch_cannot_start_native_drag(self):
        self.run_case(r"""(async()=>{
          const old=renderMessage({role:'assistant',text:'old selected answer'}).querySelector('.message-body');
          const footer=el('span','Settings');document.body.append(area,footer);
          const selection={isCollapsed:false,anchorNode:old,focusNode:footer,rangeCount:1,
            getRangeAt:()=>({intersectsNode:node=>node===$('conversation')||node===footer})};
          globalThis.getSelection=()=>selection;
          const next={...active,id:'B',title:'Task B',state:'done',messages:[],requests:[]};
          sessions.push(next);api=async()=>next;poll=refreshInspector=()=>{};
          assert.equal(await selectSession('B'),true);assert.equal(active.id,'B');
          assert.equal($('conversation').contains(old),false);
          // Removing the old document range can leave selected application
          // chrome. This drag has no intersection with the new transcript.
          selection.anchorNode=selection.focusNode=footer;
          selection.getRangeAt=()=>({intersectsNode:node=>node===footer});
          let cancelled=0;emit(document,'dragstart',{target:footer,preventDefault(){cancelled++;}});
          assert.equal(cancelled,1,'task replacement must not reopen a native chrome text-drag route');
        })()""")

    def test_cross_region_guard_preserves_reading_toolbar_click_and_explicit_file_drag(self):
        self.run_case(r"""
          const body=renderMessage({role:'assistant',text:'selected answer'}).querySelector('.message-body');
          const toolbar=el('button','Copy session ID'),grip=el('button',null,'session-drag');
          document.body.append(toolbar,area,$('sessions'));$('sessions').append(grip);
          globalThis.getSelection=()=>({isCollapsed:false,anchorNode:toolbar,focusNode:body,rangeCount:1,
            getRangeAt:()=>({intersectsNode:node=>node===$('conversation')||node===body})});
          let cancelled=0,clicks=0;toolbar.onclick=()=>clicks++;
          for(const target of [body,toolbar,grip]){
            for(const name of ['pointerdown','pointermove','pointerup','selectstart','copy','click'])
              emit(document,name,{target,button:0,buttons:name==='pointerup'?0:1,pointerId:7,
                pointerType:'mouse',preventDefault(){cancelled++;}});
          }
          toolbar.onclick();assert.equal(clicks,1);assert.equal(cancelled,0);
          // Internal file drags are registered before dragstart capture;
          // Custom MIME data does not exist until the source handler runs.
          const file=el('button'),icon=el('span');file.append(icon);body.append(file);
          WorkspaceAttachments.makeDraggable(file,'C:/fixture/result.txt','A');
          const transfer={types:[],setData(type,value){this.types.push(type);this.value=value;}};
          const event={target:icon,dataTransfer:transfer,preventDefault(){cancelled++;}};
          emit(document,'dragstart',event);assert.equal(cancelled,0);assert.equal(transfer.types.length,0);
          file.ondragstart(event);assert.equal(transfer.types[0],'application/x-company-workspace-file');
          // The source guard must not cancel inbound external file drop.
          emit(document,'drop',{target:$('prompt'),preventDefault(){cancelled++;}});
          assert.equal(cancelled,0);
        """)

    def test_document_guard_preserves_external_file_drop_through_prepare_upload_and_attachment(self):
        self.run_case(r"""(async()=>{
          const composer=$('composer'),prompt=$('prompt'),header=el('h1','Task title');
          document.body.append(header,composer);composer.append(prompt);
          prompt.value='keep this draft';attachments=['C:/fixture/kept.txt'];
          let blocked=0;emit(document,'dragstart',{target:header,preventDefault(){blocked++;}});
          assert.equal(blocked,1,'the document source guard must be installed in this scenario');

          const file={name:'외부 자료.txt',size:12,type:'text/plain'},calls=[],messages=[];
          const copiedPath='C:/managed/external-copy.txt';toast=text=>messages.push(text);
          api=async(path,body)=>{calls.push({path,body});return {ok:true};};
          fetch=async(path,options)=>{
            assert.equal(calls.length,1,'upload must follow attachment preparation');
            calls.push({path,options});
            return {ok:true,json:async()=>({path:copiedPath,name:file.name,size:file.size,copied:true})};
          };
          const transfer={types:['Files'],files:[file],
            items:[{kind:'file',webkitGetAsEntry:()=>({isDirectory:false})}],getData:()=>''};
          const event=()=>({target:prompt,dataTransfer:transfer,defaultPrevented:false,
            preventDefault(){this.defaultPrevented=true;}});
          // External input enters at dragenter/dragover/drop; it has no app
          // document dragstart. Deliver the actual registered handlers in
          // bubbling order and retain the async drop result for verification.
          const dispatch=async(name,value)=>{
            const pending=[];
            for(const node of [composer,document])
              for(const listener of node.listeners?.[name]||[])pending.push(listener(value));
            await Promise.all(pending);
          };
          const enter=event();await dispatch('dragenter',enter);
          assert.equal(enter.defaultPrevented,true);assert.equal(composer.classList.contains('drag-over'),true);
          const over=event();await dispatch('dragover',over);
          assert.equal(over.defaultPrevented,true);assert.equal(transfer.dropEffect,'copy');
          assert.equal(calls.length,0);
          const drop=event();await dispatch('drop',drop);
          assert.equal(drop.defaultPrevented,true);assert.equal(calls.length,2);
          assert.equal(calls[0].path,'/api/attachments/prepare');
          assert.deepEqual(calls[0].body,{id:'A',name:file.name,size:file.size});
          assert.equal(calls[1].path,'/api/attachments/upload?id=A');
          assert.equal(calls[1].options.method,'POST');assert.equal(calls[1].options.body,file);
          assert.equal(calls[1].options.headers['X-File-Name'],encodeURIComponent(file.name));
          assert.equal(calls[1].options.headers['Content-Type'],'application/octet-stream');
          assert.deepEqual(attachments,['C:/fixture/kept.txt',copiedPath]);
          assert.deepEqual(drafts.get('A').attachments,attachments);assert.equal(drafts.get('A').text,'keep this draft');
          assert.equal(prompt.value,'keep this draft');assert.equal($('attachments').children.length,2);
          assert.equal(WorkspaceAttachments.isCopy(copiedPath),true);assert.equal(WorkspaceAttachments.isUploading(),false);
          assert.equal(composer.classList.contains('drag-over'),false);
          assert.equal(messages.length,1);assert.match(messages[0],/1개 파일의 복사본/);
        })()""")

    def test_composer_selection_drag_is_cancelled_without_changing_text_or_keyboard_events(self):
        self.run_case(r"""
          const prompt=$('prompt');prompt.value='selected input text';
          prompt.selectionStart=0;prompt.selectionEnd=8;
          let cancelled=0;
          for(const name of ['pointerdown','pointerup','selectstart','copy','keydown','keyup','input','click'])
            emit(document,name,{target:prompt,button:0,buttons:0,pointerId:3,key:'Shift',preventDefault(){cancelled++;}});
          assert.equal(cancelled,0);assert.equal(prompt.value,'selected input text');
          assert.equal(prompt.selectionStart,0);assert.equal(prompt.selectionEnd,8);
          emit(document,'dragstart',{target:prompt,preventDefault(){cancelled++;}});
          assert.equal(cancelled,1);assert.equal(prompt.value,'selected input text');
        """)

    def test_registered_queue_handle_preserves_real_reorder_through_document_guard(self):
        self.run_case(r"""(async()=>{
          loadWorkflow();
          const state={revision:1,queue:[{id:'q1',text:'first',state:'queued'},{id:'q2',text:'second',state:'queued'}],schedules:[]};
          const calls=[];api=async(path,body)=>{if(body)calls.push(body);return state;};
          await WorkspaceWorkflow.refresh();
          const [first,second]=$('inline-queue-list').children,handle=first.children[3];
          let cancelled=0;const transfer={types:[],setData(type,value){this.types.push(type);this.value=value;}};
          const event={target:handle,dataTransfer:transfer,preventDefault(){cancelled++;}};
          assert.equal(WorkspaceWorkflow.isDragSource(handle),true);
          emit(document,'dragstart',event);assert.equal(cancelled,0);assert.equal(transfer.types.length,0);
          first.ondragstart(event);assert.equal(transfer.value,'q1');assert.equal(transfer.effectAllowed,'move');
          await second.ondrop({preventDefault(){}});
          assert.equal(calls.length,1);assert.equal(calls[0].action,'reorder');
          assert.equal(JSON.stringify(calls[0].order),JSON.stringify(['q2','q1']));
          first.ondragend();assert.equal(first.classList.contains('dragging'),false);
        })()""")

    def test_queue_drag_exception_rejects_forged_disabled_detached_and_stale_sources(self):
        self.run_case(r"""(async()=>{
          loadWorkflow();
          const state={revision:1,queue:[{id:'q1',text:'first',state:'queued'}],schedules:[]};
          api=async()=>state;await WorkspaceWorkflow.refresh();
          const list=$('inline-queue-list'),row=list.children[0],handle=row.children[3];
          function rejected(target){
            let cancelled=0;assert.equal(WorkspaceWorkflow.isDragSource(target),false);
            emit(document,'dragstart',{target,dataTransfer:{types:['application/x-company-workspace-file','text/plain']},
              preventDefault(){cancelled++;}});assert.equal(cancelled,1);
          }
          const forged=el('button',null,'inline-queue-handle');forged.draggable=true;row.append(forged);
          rejected(forged);rejected(row);rejected(row.children[1]);
          const child=el('span');handle.append(child);rejected(child);
          handle.disabled=true;rejected(handle);handle.disabled=false;
          handle.remove();rejected(handle);row.append(handle);
          row.remove();rejected(handle);list.append(row);
          handle.draggable=false;rejected(handle);handle.draggable=true;
          assert.equal(WorkspaceWorkflow.isDragSource(handle),true);
          state.queue[0].state='dispatching';rejected(handle);state.queue[0].state='queued';
          selectionGeneration++;rejected(handle);
          active={...active,id:'B'};WorkspaceWorkflow.contextChanged();rejected(handle);
        })()""")

    def test_detached_attachment_and_claimed_mime_do_not_bypass_document_guard(self):
        self.run_case(r"""
          const file=el('button');$('conversation').append(file);
          WorkspaceAttachments.makeDraggable(file,'C:/fixture/result.txt','A');file.remove();
          const forged=el('a','claimed file');forged.draggable=true;
          for(const target of [file,forged]){
            let cancelled=0;emit(document,'dragstart',{target,
              dataTransfer:{types:['application/x-company-workspace-file']},preventDefault(){cancelled++;}});
            assert.equal(cancelled,1);
          }
        """)

    def test_old_release_timer_cannot_finish_new_gesture_or_survive_reset(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'before'});
          const body=streaming.get('one:0').querySelector('.message-body');globalThis.getSelection=()=>({isCollapsed:true});
          const down={target:body,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true};
          const up={...down,buttons:0};
          emit(document,'pointerdown',down);applyDelta({messageId:'one',text:' first'});
          emit(document,'pointerup',up);assert.equal(timers.size,1);
          const retired=[...timers.values()][0];
          emit(document,'pointerdown',down);assert.equal(timers.size,0);
          applyDelta({messageId:'one',text:' second'});retired();
          assert.equal(body.textContent,'before');
          emit(document,'pointerup',up);assert.equal(timers.size,1);
          retired();assert.equal(timers.size,1);assert.equal(body.textContent,'before');
          flushTimers();assert.equal(body.textContent,'before first second');
          emit(document,'pointerdown',down);applyDelta({messageId:'one',text:' stale'});
          emit(document,'pointerup',up);assert.equal(timers.size,1);
          const beforeReset=[...timers.values()][0];WorkspaceStream.reset();assert.equal(timers.size,0);
          beforeReset();assert.equal(body.textContent,'before first second');
          assert.ok(mutations.every(observer=>observer.disconnects===1));
        """)

    def test_response_controls_and_registered_attachment_do_not_hold_updates(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'before'});
          const body=streaming.get('one:0').querySelector('.message-body');
          globalThis.getSelection=()=>({isCollapsed:true});
          const copy=el('button'),input=el('input'),summary=el('summary'),file=el('button');
          body.append(copy,input,summary,file);WorkspaceAttachments.makeDraggable(file,'C:/fixture/result.txt','A');
          for(const target of [copy,input,summary,file]){
            emit(document,'pointerdown',{target,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true});
            let applied=0;
            assert.equal(WorkspaceStream.deferSelected(body,'new display',()=>applied++),false);
            assert.equal(applied,0);
            emit(document,'pointerup',{target,button:0,buttons:0,pointerId:1,pointerType:'mouse'});
          }
        """)

    def test_drag_from_old_message_protects_live_body_until_selection_clears(self):
        self.run_case(r"""
          const old=renderMessage({role:'user',text:'previous request'}).querySelector('.message-body');
          applyDelta({messageId:'one',text:'live response'});
          const body=streaming.get('one:0').querySelector('.message-body');
          const selection={isCollapsed:true,anchorNode:old,focusNode:old};globalThis.getSelection=()=>selection;
          emit(document,'pointerdown',{target:old,button:0,buttons:1,pointerId:2,pointerType:'mouse',isPrimary:true});
          applyDelta({messageId:'one',text:' while dragging across messages'});
          assert.equal(body.textContent,'live response');
          selection.isCollapsed=false;selection.focusNode=body;
          emit(document,'selectionchange');
          emit(document,'pointerup',{target:body,button:0,buttons:0,pointerId:2,pointerType:'mouse'});
          flushTimers();assert.equal(body.textContent,'live response');
          selection.isCollapsed=true;emit(document,'selectionchange');flushTimers();
          assert.equal(body.textContent,'live response while dragging across messages');
        """)

    def test_cancel_blur_hidden_and_buttons_zero_do_not_leave_rendering_held(self):
        self.run_case(r"""
          for(const end of ['pointercancel','blur','hidden','buttons-zero']){
            WorkspaceStream.reset();streaming.clear();$('conversation').replaceChildren();document.hidden=false;
            applyDelta({messageId:'one',text:'before'});
            const body=streaming.get('one:0').querySelector('.message-body');
            globalThis.getSelection=()=>({isCollapsed:true,anchorNode:body,focusNode:body});
            emit(document,'pointerdown',{target:body,button:0,buttons:1,pointerId:3,pointerType:'mouse',isPrimary:true});
            applyDelta({messageId:'one',text:' after'});assert.equal(body.textContent,'before');
            if(end==='pointercancel')emit(document,'pointercancel',{target:body,pointerId:3,pointerType:'mouse'});
            else if(end==='blur')emit(globalThis,'blur');
            else if(end==='hidden'){document.hidden=true;emit(document,'visibilitychange');document.hidden=false;emit(document,'visibilitychange');}
            else emit(document,'pointermove',{target:$('prompt'),buttons:0,pointerId:3,pointerType:'mouse'});
            flushTimers();flushFrames();assert.equal(body.textContent,'before after',end);
            applyDelta({messageId:'one',text:' next'});assert.equal(body.textContent,'before after next',end);
          }
        """)

    def test_secondary_pointer_release_does_not_end_primary_reading_gesture(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'before'});
          const body=streaming.get('one:0').querySelector('.message-body');
          globalThis.getSelection=()=>({isCollapsed:true});
          emit(document,'pointerdown',{target:body,button:0,buttons:1,pointerId:4,pointerType:'mouse',isPrimary:true});
          applyDelta({messageId:'one',text:' held'});
          emit(document,'pointerdown',{target:$('prompt'),button:0,buttons:1,pointerId:8,pointerType:'touch',isPrimary:false});
          flushTimers();assert.equal(body.textContent,'before');
          emit(document,'pointerup',{target:body,button:0,buttons:0,pointerId:8,pointerType:'touch',isPrimary:false});
          flushTimers();assert.equal(body.textContent,'before');
          emit(document,'pointerup',{target:body,button:0,buttons:0,pointerId:4,pointerType:'mouse',isPrimary:true});
          flushTimers();assert.equal(body.textContent,'before held');
        """)

    def test_reset_and_new_pointer_press_retire_previous_gesture(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'old'});
          const old=streaming.get('one:0').querySelector('.message-body');
          globalThis.getSelection=()=>({isCollapsed:true});
          emit(document,'pointerdown',{target:old,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true});
          applyDelta({messageId:'one',text:' stale'});assert.equal(old.textContent,'old');
          // A new press outside the transcript retires a missed old release.
          emit(document,'pointerdown',{target:$('prompt'),button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true});
          flushTimers();assert.equal(old.textContent,'old stale');
          emit(document,'pointerdown',{target:old,button:0,buttons:1,pointerId:1,pointerType:'mouse',isPrimary:true});
          applyDelta({messageId:'one',text:' discarded'});WorkspaceStream.reset();
          streaming.clear();$('conversation').replaceChildren();active={...active,id:'B'};
          applyDelta({messageId:'new',text:'new session'});
          const fresh=streaming.get('new:0').querySelector('.message-body');
          emit(document,'pointerup',{target:old,button:0,buttons:0,pointerId:1,pointerType:'mouse'});flushTimers();
          assert.equal(fresh.textContent,'new session');assert.equal(old.textContent,'old stale');
        """)

    def test_shorter_final_preserves_selection_and_accounts_for_visible_text(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'long provisional response'});
          const article=streaming.get('one:0'),body=article.querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          globalThis.WorkspaceRichContent={render(node,text){node.textContent=text;return true;}};
          renderMessage({role:'assistant',messageId:'one',text:'final'});
          assert.equal(body.textContent,'long provisional response');
          assert.equal(Number(article.dataset.messageSize),'long provisional response'.length);
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.equal(body.textContent,'final');assert.equal(Number(article.dataset.messageSize),5);
        """)

    def test_force_transcript_trimming_invalidates_larger_selected_snapshot(self):
        self.run_case(r"""
          applyDelta({messageId:'one',text:'x'.repeat(100000)});
          const first=streaming.get('one:0'),body=first.querySelector('.message-body');
          const selection={isCollapsed:false,anchorNode:body,focusNode:body};globalThis.getSelection=()=>selection;
          applyDelta({messageId:'one',text:'extra'});
          for(let i=2;i<=6;i++)applyDelta({messageId:String(i),text:'y'.repeat(100000)});
          assert.equal(body.textContent.length,0);
          selection.isCollapsed=true;emit(document,'selectionchange');
          assert.equal(body.textContent.length,0);
          const total=[...streaming.values()].reduce((sum,node)=>sum+node.querySelector('.message-body').textContent.length,0);
          assert.ok(total<=500000);
        """)


if __name__ == '__main__':
    unittest.main()
