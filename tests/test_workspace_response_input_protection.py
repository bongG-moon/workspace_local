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
const scenario=process.argv[3];
""")


@unittest.skipUnless(NODE, "Node.js is required for response input regressions")
class WorkspaceResponseInputProtectionTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), SETUP + script,
             str(ROOT / "local_app/web/rendering.js"), str(ROOT / "local_app/web/attachments.js"),
             str(ROOT / "local_app/web/rich-content.js")],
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
          // Selecting, copying and clicking have no listener that cancels them.
          for(const name of ['pointerdown','selectstart','copy','click'])assert.equal(($('conversation').listeners?.[name]||[]).length,0);
          const file=el('button'),icon=el('span');file.append(icon);body.append(file);
          WorkspaceAttachments.makeDraggable(file,'C:/fixture/file.txt','A');
          const transfer={types:[],setData(type,value){this.types.push(type);this.value=value;},getData(){return this.value;}};
          let cancelled=0;const event={target:icon,preventDefault(){cancelled++;},dataTransfer:transfer};
          emit($('conversation'),'dragstart',event);assert.equal(cancelled,0);assert.equal(transfer.types.length,0);
          file.ondragstart(event);assert.equal(transfer.types[0],'application/x-company-workspace-file');
          const queueHandle=el('button'),taskGrip=el('button');
          for(const target of [queueHandle,taskGrip])emit($('conversation'),'dragstart',{target,preventDefault(){cancelled++;}});
          assert.equal(cancelled,0);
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
