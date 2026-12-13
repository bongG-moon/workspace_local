"""Archive search, restore and permanent deletion behavior using shipped JavaScript, no live app."""
from pathlib import Path
import subprocess
import unittest

from tests.test_workspace_frontend_state import HARNESS, NODE

ROOT = Path(__file__).resolve().parents[1]
SETUP = r"""
const proto=Object.getPrototypeOf($('sessions'));
proto.querySelectorAll=function(selector){let out=[];for(const child of this.children){if(child.tagName===selector.toUpperCase())out.push(child);out.push(...(child.querySelectorAll?.(selector)||[]));}return out;};
proto.close=function(value=''){this.returnValue=value;this.open=false;this.onclose?.();for(const fn of this.listeners?.close||[])fn();};
const oldCreate=document.createElement,oldGet=document.getElementById,created=new Map();
document.createElement=tag=>{const node=oldCreate(tag);Object.defineProperty(node,'id',{get(){return this._id;},set(value){this._id=value;created.set(value,this);}});return node;};
document.getElementById=id=>created.get(id)||oldGet(id);
let timers=[],notices=[],restored=[],deleted=[],calls=[],reply=[];
setTimeout=fn=>{timers.push(fn);return timers.length;};clearTimeout=id=>{timers[id-1]=null;};
const tick=async()=>{await Promise.resolve();await Promise.resolve();};
const hooks={confirmAction,onDelete:id=>deleted.push(id),api:(path,body)=>{calls.push({path,body});return new Promise(resolve=>reply.push(resolve));},toast:text=>notices.push(text),onRestore:row=>restored.push(row),showDialog:id=>document.getElementById(id).showModal()};
"""


@unittest.skipUnless(NODE, 'Node.js is required')
class ArchivedHistoryFrontendTests(unittest.TestCase):
    def run_case(self, code):
        module = (ROOT/'local_app/web/archived-tasks.js').read_text(encoding='utf-8')
        script = SETUP + module + '\nconst archive=WorkspaceArchivedTasks.mount(hooks);\n' + code
        result = subprocess.run([NODE, '-', str(ROOT/'local_app/web/app.js'), script],
                                input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr or result.stdout)

    def test_closed_dialog_discards_late_list_response_and_releases_rows(self):
        self.run_case(r"""(async()=>{
          archive.open();assert.equal(calls.length,1);document.getElementById('archived-tasks-dialog').close();
          reply.shift()({sessions:[{id:'A',title:'old'}],total:1});await tick();
          assert.equal($('archived-tasks-list').children.length,0);assert.equal(calls.length,1);
        })()""")

    def test_search_debounces_and_stale_response_cannot_replace_latest_query(self):
        self.run_case(r"""(async()=>{
          archive.open();const old=reply.shift();$('archived-tasks-query').value='분석';$('archived-tasks-query').oninput();
          assert.equal(calls.length,1);for(const timer of timers)timer?.();assert.equal(calls.length,2);
          assert.match(calls[1].path,/offset=0/);reply.shift()({sessions:[{id:'new',title:'새 결과'}],total:1,activeCount:1,activeLimit:500});await tick();
          old({sessions:[{id:'old',title:'이전 결과'}],total:1});await tick();
          assert.equal($('archived-tasks-list').children[0].children[0].children[0].textContent,'새 결과');
        })()""")

    def test_delete_initial_focus_cancel_and_late_confirmation_never_submit(self):
        self.run_case(r"""(async()=>{
          archive.open();reply.shift()({sessions:[{id:'A',title:'<A>',workspace:'C:/work'}],total:1});await tick();
          const trash=$('archived-tasks-list').querySelector('.archived-task-delete');
          assert.equal(trash.title,'완전 삭제');assert.equal(trash.getAttribute('aria-label'),'<A> 완전 삭제');
          trash.onclick();assert.equal(calls.length,1);assert.equal(document.activeElement,$('action-cancel'));
          assert.equal($('action-title').textContent,'업무를 완전히 삭제할까요?');
          assert($('action-dialog').classList.contains('archived-task-delete-confirm'));
          assert.match($('action-message').textContent,/<A>[\s\S]*C:\/work[\s\S]*원본 파일/);
          assert.equal($('action-confirm').textContent,'완전 삭제');assert($('action-confirm').classList.contains('danger-button'));
          $('action-dialog').oncancel({preventDefault(){}});await tick();assert.equal(calls.length,1);
          const other=confirmAction({title:'다른 작업',message:'다른 작업',danger:true});
          assert(!$('action-dialog').classList.contains('archived-task-delete-confirm'));$('action-cancel').onclick();await other;
          trash.onclick();$('archived-tasks-dialog').close();$('action-confirm').onclick();await tick();
          assert.equal(calls.length,1);assert.equal(deleted.length,0);
        })()""")

    def test_delete_submits_once_and_reloads_filtered_last_page(self):
        self.run_case(r"""(async()=>{
          archive.open();reply.shift()({sessions:[],total:0});await tick();
          const query=$('archived-tasks-query'),list=$('archived-tasks-list');
          query.value='folder';query.oninput();for(const timer of timers)timer?.();
          reply.shift()({sessions:[{id:'A'}],total:51});await tick();
          const stale=list.querySelector('.archived-task-delete');
          $('archived-tasks-next').onclick();stale.onclick();assert(!$('action-dialog').open);
          reply.shift()({sessions:[{id:'Z'}],total:51});await tick();
          const trash=list.querySelector('.archived-task-delete'),restore=list.children[0].children[1];
          trash.onclick();trash.onclick();restore.onclick();assert.equal(calls.length,3);
          $('action-confirm').onclick();await tick();trash.onclick();restore.onclick();
          assert(query.disabled&&restore.disabled&&trash.disabled);assert.equal(calls.length,4);
          assert.equal(calls[3].path,'/api/sessions/delete');assert.deepEqual(calls[3].body,{id:'Z',confirmed:true});
          reply.shift()({ok:true,deletedId:'Z',cleanupPending:true});await tick();
          assert.deepEqual(deleted,['Z']);assert.equal(restored.length,0);assert.match(notices[0],/다음 실행/);
          assert.equal(query.value,'folder');assert.match(calls[4].path,/q=folder&offset=50/);
          reply.shift()({sessions:[],total:50});await tick();
          assert.match(calls[5].path,/q=folder&offset=0/);reply.shift()({sessions:[{id:'A'}],total:50});await tick();
          assert($('archived-tasks-dialog').open);assert(!query.disabled);
          assert.equal(list.children.length,1);assert($('archived-tasks-next').disabled);
          trash.onclick();assert(!$('action-dialog').open);
        })()""")

    def test_delete_rejected_or_wrong_id_keeps_row_and_never_clears_client_state(self):
        self.run_case(r"""(async()=>{
          archive.open();reply.shift()({sessions:[{id:'A'}],total:1});await tick();
          const list=$('archived-tasks-list'),trash=list.querySelector('.archived-task-delete');
          trash.onclick();$('action-confirm').onclick();await tick();
          reply.shift()(Promise.reject(Error('실행 중인 업무입니다.')));await tick();await tick();
          assert.match($('archived-tasks-status').textContent,/실행 중/);assert(!trash.disabled);
          trash.onclick();$('action-confirm').onclick();await tick();reply.shift()({ok:true,deletedId:'B'});await tick();
          assert.match($('archived-tasks-status').textContent,/삭제 결과/);
          assert.equal(deleted.length,0);assert.equal(notices.length,0);assert.equal(list.children.length,1);
          assert(!trash.disabled&&!$('archived-tasks-close').disabled);
        })()""")

    def test_client_cleanup_keeps_other_tasks_and_cannot_replace_newer_groups(self):
        self.run_case(r"""(async()=>{
          const removed=[];
          globalThis.WorkspaceDraftPersistence={forget:id=>removed.push('draft:'+id)};
          globalThis.WorkspaceShortcuts={forgetSession:id=>removed.push('stash:'+id)};
          globalThis.WorkspaceAttachments={forgetSession:id=>removed.push('files:'+id)};
          api=hooks.api;modeViews.work.selected='B';latestSessionTitles.set('A','del');latestSessionTitles.set('B','keep');
          boot.sessionGroups={revision:2,assignments:{A:'one',B:'one'}};
          forgetArchivedTask('A');assert.deepEqual(removed,['draft:A','files:A','stash:A']);
          assert(hiddenSessionIds.has('A'));assert(!hiddenSessionIds.has('B'));
          assert(!latestSessionTitles.has('A'));assert.equal(latestSessionTitles.get('B'),'keep');
          assert.equal(modeViews.work.selected,'B');assert.equal(calls[0].path,'/api/session-groups');
          reply.shift()({revision:3,assignments:{B:'one'}});await tick();assert.equal(boot.sessionGroups.revision,3);
          forgetArchivedTask('B');assert.equal(modeViews.work.selected,null);
          boot.sessionGroups={revision:5,assignments:{C:'two'}};
          reply.shift()({revision:4,assignments:{}});await tick();
          assert.equal(boot.sessionGroups.revision,5);assert.equal(boot.sessionGroups.assignments.C,'two');
          forgetArchivedTask('other');assert.equal(calls.length,2);
        })()""")

    def test_restore_sends_only_explicit_id_once_and_never_executes_a_request(self):
        self.run_case(r"""(async()=>{
          archive.open();reply.shift()({sessions:[{id:'A',title:'초안 업무',workspace:'C:/work'}],total:1,activeCount:0,activeLimit:500});await tick();
          const button=$('archived-tasks-list').children[0].children[1];button.onclick();button.onclick();
          assert.equal(calls.length,2);assert.equal(calls[1].path,'/api/sessions/restore');assert.equal(calls[1].body.id,'A');
          reply.shift()({ok:true,restored:true,session:{id:'A',trusted:false}});await tick();
          assert.equal(restored.length,1);assert.equal(restored[0].session.trusted,false);
          assert.equal(document.getElementById('archived-tasks-dialog').open,false);assert.equal($('archived-tasks-list').children.length,0);
          assert.equal(calls.length,2);
        })()""")


if __name__ == '__main__': unittest.main()
