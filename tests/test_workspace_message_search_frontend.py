"""Use delayed local replies to exercise the real search/dialog event handlers."""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS as BASE_HARNESS, NODE

WEB = Path(__file__).resolve().parents[1] / "local_app/web"
HARNESS = BASE_HARNESS.replace("const scenario=process.argv[3];", r"""
Object.defineProperty(Element.prototype, 'id', {
  set(id){nodes.set(id,this); this.name=id;}, get(){return this.name;}
});
Element.prototype.after=function(...items){this.parent.append(...items);};
Element.prototype.fire=function(name,event={}) {
  for (const listener of this.listeners?.[name]||[]) listener(event);
  return this['on'+name]?.(event);
};
Element.prototype.click=function(){if (!this.disabled) return this.fire('click');};
Element.prototype.close=function(){this.open=false;this.fire('close');};
context.flush=()=>new Promise(done=>setImmediate(done));
context.flatText=function flatText(node){return [node.textContent||'',...(node.children||[]).map(flatText)].join(' ');};
get('tasks-dialog').id='tasks-dialog';
get('tasks-dialog').append(get('task-search'),get('all-sessions'),get('tasks-empty'));
get('.message-search-wrap').append(get('session-search'));
vm.runInContext(fs.readFileSync(process.argv[4],'utf8'),context,{filename:'message-search.js'});
vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'message-targets.js'});
const scenario=process.argv[3];
""")

SETUP = r"""
const side=$('session-search'), input=$('task-search'), dialog=$('tasks-dialog');
const list=$('message-search-list'), status=$('message-search-status');
const write=(node,value)=>{node.value=value;node.fire('input');};
const enter=(node,opts={})=>{
  const event={key:'Enter',preventDefault(){this.defaultPrevented=true;},...opts};
  node.fire('keydown',event);
  return event.defaultPrevented===true;
};
const hit={id:'A',role:'assistant',entryId:'123',title:'검토',snippet:'**설비 점검** <img src=x>',updated:123};
const calls=[];
api=(path,body,signal)=>new Promise((resolve,reject)=>calls.push({path,body,signal,resolve,reject}));
sessions=[{id:'A',kind:'work',title:'검토',workspace:'A'}, {id:'B',kind:'chat',title:'대화'}];
renderSessions();
"""


@unittest.skipUnless(NODE, "Node.js is required for message search UI checks")
class WorkspaceMessageSearchFrontendTests(unittest.TestCase):
    def run_case(self, script):
        result = subprocess.run(
            [NODE, "-", str(WEB / "app.js"), SETUP + "(async()=>{" + script + "})()",
             str(WEB / "message-search.js"), str(WEB / "message-targets.js")],
            input=HARNESS, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_open_only_on_explicit_action_and_skip_ime_confirmation(self):
        self.run_case(r"""
          assert.equal(enter(side),false);
          assert.equal($('message-search-open').hidden,true);
          write(side,'검토');
          assert.equal($('message-search-open').hidden,false);
          for(const option of ['isComposing','ctrlKey','altKey','shiftKey','metaKey','repeat','defaultPrevented'])
            enter(side,{[option]:true});
          enter(side,{keyCode:229});
          side.fire('compositionstart');enter(side);side.fire('compositionend');
          assert.ok(!dialog.open);assert.equal(calls.length,0);
          write(side,'설비 점검');assert.ok(enter(side));
          assert.equal(dialog.open,true);assert.equal(input.value,'설비 점검');
          assert.equal(calls[0].path,'/api/message-search');
          assert.deepEqual(calls[0].body,{kind:'work',query:'설비 점검'});
          enter(input);renderSessions();assert.equal(calls.length,1);
          calls[0].resolve({items:[hit]});await flush();
          assert.equal(list.children.length,1);
          assert.equal(list.querySelector('mark').textContent,'설비 점검');
          assert.match(flatText(list),/답변/);assert.ok(!flatText(list).includes('**'));
          assert.match(flatText(list),/<img src=x>/);assert.equal(list.querySelector('img'),null);
          assert.equal($('all-sessions').children.length,0);
          let opened;globalThis.openMessageTarget=async row=>{assert.equal(dialog.open,false);opened=row;};
          await list.querySelector('.message-search-hit').click();
          assert.equal(opened,hit);assert.equal(list.children.length,0);assert.equal(side.value,'설비 점검');
        """)

    def test_edit_close_or_mode_change_discards_old_page(self):
        self.run_case(r"""
          write(side,'검색어');$('message-search-open').click();
          write(input,'새 요청');assert.ok(calls[0].signal.aborted);assert.equal(calls.length,1);
          enter(input,{isComposing:true});assert.equal(calls.length,1);
          $('message-search-submit').click();assert.equal(calls.length,2);
          calls[1].resolve({items:[hit]});await flush();
          calls[0].resolve({items:[]});await flush();assert.equal(list.children.length,1);
          enter(input);dialog.close();assert.ok(calls[2].signal.aborted);
          $('message-search-open').click();
          dialog.fire('close');assert.equal(calls[3].signal.aborted,false);
          currentMode='chat';renderSessions();assert.ok(calls[3].signal.aborted);
          assert.equal(dialog.open,false);
          calls[2].resolve({items:[hit]});calls[3].resolve({items:[hit]});await flush();
          assert.equal(list.children.length,0);
          write(side,'새 검색');enter(side);assert.equal(calls[4].body.kind,'chat');
        """)

    def test_paging_replaces_old_snippets_and_preserves_query(self):
        self.run_case(r"""
          write(side,'점검');enter(side);
          calls[0].resolve({items:[],cursor:'next1',pageCursor:'first'});await flush();
          assert.match(status.textContent,/여기까지/);assert.equal($('message-search-next').hidden,false);
          $('message-search-next').click();
          assert.deepEqual(calls[1].body,{kind:'work',query:'점검',cursor:'next1'});
          calls[1].resolve({items:Array(20).fill(hit),cursor:'next2'});await flush();
          assert.equal(list.children.length,20);
          $('message-search-next').click();
          calls[2].resolve({items:[hit],skipped:1});await flush();
          assert.equal(list.children.length,1);assert.match(status.textContent,/일부 대화/);
          assert.equal($('message-search-next').hidden,true);
          $('message-search-prev').click();assert.equal(calls[3].body.cursor,'next1');
          calls[3].resolve({items:[hit],cursor:'next2'});await flush();
          $('message-search-prev').click();assert.equal(calls[4].body.cursor,'first');
          calls[4].resolve({items:[],cursor:'next1',pageCursor:'first'});await flush();
          write(input,'가'.repeat(161));enter(input);
          assert.match(status.textContent,/160/);assert.equal(calls.length,5);
          write(input,'점검');enter(input);
          calls[5].reject(Error('일시적 오류'));await flush();
          assert.equal(status.textContent,'일시적 오류');assert.equal($('message-search-submit').hidden,false);
        """)

    def test_title_filter_is_local_and_bookmark_view_handles_missing_entries(self):
        self.run_case(r"""
          $('message-search-all').click();assert.equal(dialog.open,true);
          write(input,'검토');assert.equal($('all-sessions').children.length,1);assert.equal(calls.length,0);
          $('message-scope-bookmarks').click();assert.equal(calls[0].path,'/api/bookmarks');
          assert.deepEqual(calls[0].body,{kind:'work',query:''});
          calls[0].resolve({items:[{...hit,missing:true,bookmarked:true}]});await flush();
          assert.match(flatText(list),/보관 범위/);assert.ok(list.querySelector('.message-search-hit').disabled);
          const failed=list.querySelector('.remove-message-bookmark').click();
          assert.deepEqual(calls[1].body,{id:'A',entryId:'123',bookmarked:false});
          calls[1].reject(Error('저장 실패'));await failed;
          assert.equal(list.children.length,1);
          const saved=list.querySelector('.remove-message-bookmark').click();
          calls[2].resolve(calls[2].body);await saved;
          assert.equal(list.children.length,0);
          write(input,'점검');assert.equal(calls.length,3);enter(input);
          assert.equal(calls[3].body.query,'점검');
          $('message-scope-sessions').click();assert.ok(calls[3].signal.aborted);
          assert.equal(input.value,'검토');assert.equal($('all-sessions').hidden,false);
          assert.equal($('all-sessions').children.length,1);
        """)

    def test_transcript_unmark_updates_open_page_and_filters_a_late_page_reply(self):
        self.run_case(r"""
          const other={...hit,id:'another',title:'다른 업무'};
          const save=setMessageBookmark(hit,false);
          $('message-search-all').click();$('message-scope-bookmarks').click();
          calls[1].resolve({items:[hit,other],cursor:'next'});await flush();
          const retained=list.children[1];list.scrollTop=36;
          calls[0].resolve(calls[0].body);assert.ok(await save);
          assert.equal(list.children.length,1);assert.equal(list.firstChild,retained);assert.equal(list.scrollTop,36);
          assert.equal($('message-search-next').hidden,false);assert.equal(calls.length,2);
          const late=setMessageBookmark(other,false);
          $('message-search-next').click();assert.equal(calls[3].body.cursor,'next');
          calls[2].resolve(calls[2].body);assert.ok(await late);
          calls[3].resolve({items:[other]});await flush();
          assert.equal(list.children.length,0);assert.equal($('message-search-prev').hidden,false);
        """)

    def test_transcript_mark_refreshes_only_the_submitted_filter_and_preserves_scroll(self):
        self.run_case(r"""
          const other={...hit,entryId:'another',title:'다른 답변'};
          const save=setMessageBookmark(hit,true);
          $('message-search-all').click();$('message-scope-bookmarks').click();
          write(input,'점검');enter(input);
          calls[2].resolve({items:[other]});await flush();
          const retained=list.firstChild;list.scrollTop=42;dialog.scrollTop=12;
          calls[0].resolve(calls[0].body);assert.ok(await save);
          assert.deepEqual(calls[3].body,{kind:'work',query:'점검'});
          calls[3].resolve({items:[hit,other]});await flush();
          assert.equal(list.children[1],retained);assert.equal(input.value,'점검');
          assert.equal(list.scrollTop,42);assert.equal(dialog.scrollTop,12);
          const pending=setMessageBookmark(other,true);
          write(input,'아직 입력 중');calls[4].resolve(calls[4].body);await pending;
          assert.equal(calls.length,5);assert.equal(input.value,'아직 입력 중');
          assert.equal($('message-search-submit').hidden,false);
        """)

    def test_mark_during_load_supersedes_stale_snapshot_without_interrupting_later_pages(self):
        self.run_case(r"""
          const save=setMessageBookmark(hit,true);
          $('message-search-all').click();$('message-scope-bookmarks').click();
          calls[0].resolve(calls[0].body);assert.ok(await save);
          assert.ok(calls[1].signal.aborted);
          calls[2].resolve({items:[hit],cursor:'second',pageCursor:'first'});await flush();
          calls[1].resolve({items:[]});await flush();assert.equal(list.children.length,1);
          $('message-search-next').click();
          calls[3].resolve({items:[hit]});await flush();
          const later=setMessageBookmark({...hit,entryId:'later'},true);
          calls[4].resolve(calls[4].body);await later;
          assert.equal(calls.length,5);assert.equal($('message-search-prev').hidden,false);
          $('message-search-prev').click();assert.equal(calls[5].body.cursor,null);
          dialog.close();calls[5].resolve({items:[hit]});await flush();assert.equal(list.children.length,0);
        """)
