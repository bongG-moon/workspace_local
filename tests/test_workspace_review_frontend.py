"""Exercise the shipped review/branch UI with delayed, synthetic API replies.

The DOM double checks state and request ownership, not visual rendering. These
tests never read a Claude profile, execute a CLI, or use a network connection.
"""
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
class Element {
  constructor(tag='div') {
    this.tagName=tag.toUpperCase(); this.children=[]; this.dataset={};
    this.attributes={}; this.style={}; this.textContent=''; this._value=''; this.disabled=false;
    this.hidden=false; this.open=false; this.isConnected=true; this.listeners={};
  }
  get value(){return this.tagName==='SELECT'&&!this._value ? this.children[0]?.value||'' : this._value;}
  set value(value){this._value=value;}
  get firstElementChild(){return this.children[0];}
  contains(node){return this===node||this.children.some(n=>n.contains(node));}
  querySelectorAll(selector){const found=[];for(const node of this.children){
    if(node.className?.split(' ').includes(selector.slice(1)))found.push(node);
    found.push(...node.querySelectorAll(selector));
  }return found;}
  scrollIntoView(){this.scrolled=true;}
  setSelectionRange(start,end){this.selectionStart=start;this.selectionEnd=end;}
  dispatchEvent(event){for(const fn of this.listeners[event.type]||[])fn(event);}
  append(...nodes){for(const node of nodes){
    if(node?.tagName==='FRAGMENT')this.append(...node.children);
    else if(typeof node==='string')this.children.push(Object.assign(new Element('#text'),{textContent:node}));
    else this.children.push(node);
  }}
  replaceChildren(...nodes){this.children=[];this._value='';this.textContent='';this.append(...nodes);}
  setAttribute(key,value){this.attributes[key]=String(value);}
  addEventListener(name,fn){(this.listeners[name] ||= []).push(fn);}
  showModal(){this.open=true;}
  close(){if(!this.open)return;this.open=false;for(const fn of this.listeners.close||[])fn();}
  focus(){context.document.activeElement=this;}
  set innerHTML(_){throw new Error('Untrusted review content must never become HTML');}
}
const nodes=new Map();
const get=id=>{if(!nodes.has(id))nodes.set(id,new Element(id==='changes-run'?'select':id.endsWith('-dialog')?'dialog':'div'));return nodes.get(id);};
get('context-notice').hidden=true;get('handoff-origin').hidden=true;
get('context-meter').hidden=get('context-control').hidden=get('context-panel').hidden=true;
get('context-recent-auto').after=node=>get('context-panel').append(node);
const context={assert,console,encodeURIComponent,Date,Event,clearTimeout,setTimeout,
  active:{id:'A',title:'업무 A',workspace:'C:/fixture/A',state:'done',sessionId:'native-session-A'},
  boot:{demo:false},sending:false,appClosed:false,sessions:[],selectedSessions:[],toasts:[],renderCount:0,
  document:{activeElement:new Element('button'),createDocumentFragment:()=>new Element('fragment'),
    createElementNS:(namespaceURI,tag)=>Object.assign(new Element(tag),{namespaceURI})},
  $:get,el:(tag,text,kind)=>{const node=new Element(tag);node.textContent=text||'';node.className=kind||'';return node;},
  when:stamp=>'시각 '+stamp,showDialog:id=>get(id).showModal(),
  api:async()=>{throw new Error('Unexpected API request');},
  flush:()=>new Promise(resolve=>setImmediate(resolve)),
  flatText:node=>[node.textContent||'',...node.children.map(context.flatText)].join(' '),
};
context.renderSessions=()=>context.renderCount++;
context.selectSession=async id=>{context.selectedSessions.push(id);context.active=context.sessions.find(row=>row.id===id);};
context.toast=message=>context.toasts.push(message);
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'productivity.js'});
setImmediate(async()=>{
  try{await vm.runInContext(process.argv[3],context,{filename:'scenario.js'});}
  catch(error){console.error(error.stack||error);process.exitCode=1;}
});
"""
FIXTURE = r"""
sessions=[{...active}];
const file=(id='same-file',name='report.html')=>({id,name,change:'modified',textAvailable:true});
const run=(runId,files=[file()],status='complete')=>({runId,files,status,startedAt:1,finishedAt:2,before:{},after:{}});
const answer=text=>({status:'text',version:'captured',diff:'-old\n+'+text+'\n'});
const child={id:'child',title:'분기 대화',workspace:'C:/fixture/A',state:'idle',messages:[{text:'inherited'}],artifacts:[{name:'old'}]};
"""


@unittest.skipUnless(NODE, 'Node.js is required for productivity UI state checks')
class WorkspaceProductivityFrontendTests(unittest.TestCase):
    def run_case(self, javascript):
        result = subprocess.run(
            [NODE, '-', str(ROOT / 'local_app/web/productivity.js'), FIXTURE + javascript],
            input=HARNESS, text=True, encoding='utf-8', capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_same_file_in_different_runs_rejects_out_of_order_response(self):
        self.run_case(r"""(async()=>{
          const pending=[];
          api=async(path,body)=>{
            assert.equal(body,undefined);
            if(path.startsWith('/api/changes?'))return {runs:[run('first'),run('second')]};
            return new Promise(resolve=>pending.push({path,resolve}));
          };
          await WorkspaceProductivityActions.openChanges();
          assert.equal(pending.length,1);assert.match(pending[0].path,/run=first/);
          $('changes-run').value='second';$('changes-run').onchange();
          assert.equal(pending.length,2);assert.match(pending[1].path,/run=second/);
          pending[1].resolve(answer('SECOND CAPTURE'));await flush();
          pending[0].resolve(answer('FIRST STALE CAPTURE'));await flush();
          assert.match(flatText($('changes-content')),/SECOND CAPTURE/);
          assert.doesNotMatch(flatText($('changes-content')),/FIRST STALE/);
          assert.equal($('changes-run').value,'second');
        })()""")

    def test_same_file_run_round_trip_also_rejects_first_pending_response(self):
        self.run_case(r"""(async()=>{
          const pending=[];
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('first'),run('second')]}:
            new Promise(resolve=>pending.push(resolve));
          await WorkspaceProductivityActions.openChanges();
          $('changes-run').value='second';$('changes-run').onchange();
          $('changes-run').value='first';$('changes-run').onchange();
          assert.equal(pending.length,3);
          pending[2](answer('CURRENT FIRST'));await flush();
          pending[0](answer('OLD FIRST'));pending[1](answer('OLD SECOND'));await flush();
          assert.match(flatText($('changes-content')),/CURRENT FIRST/);
          assert.doesNotMatch(flatText($('changes-content')),/OLD FIRST|OLD SECOND/);
        })()""")

    def test_switching_to_empty_capturing_run_cannot_restore_previous_diff(self):
        self.run_case(r"""(async()=>{
          let reply;
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('first'),run('waiting',[],'capturing')]}:
            new Promise(resolve=>reply=resolve);
          await WorkspaceProductivityActions.openChanges();
          $('changes-run').value='waiting';$('changes-run').onchange();
          reply(answer('STALE'));await flush();
          assert.equal($('changes-layout').hidden,true);
          assert.equal($('changes-content').children.length,0);
          assert.match($('changes-empty').textContent,/업무가 끝나면/);
        })()""")

    def test_close_discards_pending_list_and_releases_content(self):
        self.run_case(r"""(async()=>{
          let reply;api=()=>new Promise(resolve=>reply=resolve);
          const request=WorkspaceProductivityActions.openChanges();
          $('changes-close').onclick();reply({runs:[run('late')]});await request;
          assert.equal($('changes-dialog').open,false);
          assert.equal($('changes-run').children.length,0);
          assert.equal($('changes-files').children.length,0);
          assert.equal($('changes-content').children.length,0);
        })()""")

    def test_context_change_rejects_old_list_and_comparison_replies(self):
        self.run_case(r"""(async()=>{
          let oldDiff;
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('A-run')]}:
            new Promise(resolve=>oldDiff=resolve);
          await WorkspaceProductivityActions.openChanges();
          active={...active,id:'B',title:'업무 B'};WorkspaceProductivityActions.contextChanged();
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('B-run')]}:answer('B CONTENT');
          await WorkspaceProductivityActions.openChanges();await flush();
          oldDiff(answer('OLD A CONTENT'));await flush();
          assert.match(flatText($('changes-content')),/B CONTENT/);
          assert.doesNotMatch(flatText($('changes-content')),/OLD A/);
          assert.equal($('changes-run').value,'B-run');
        })()""")

    def test_late_previous_workspace_list_does_not_replace_new_workspace_runs(self):
        self.run_case(r"""(async()=>{
          let oldList;
          api=()=>new Promise(resolve=>oldList=resolve);
          const oldRequest=WorkspaceProductivityActions.openChanges();
          active={...active,id:'B',title:'업무 B'};WorkspaceProductivityActions.contextChanged();
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('B-run')]}:answer('B CONTENT');
          await WorkspaceProductivityActions.openChanges();await flush();
          oldList({runs:[run('OLD-A-run')]});await oldRequest;await flush();
          assert.equal($('changes-run').value,'B-run');
          assert.equal($('changes-run').children.length,1);
          assert.match(flatText($('changes-content')),/B CONTENT/);
          assert.equal($('changes-dialog').open,true);
        })()""")

    def test_metadata_limits_have_korean_copy_and_no_html_interpretation(self):
        self.run_case(r"""(async()=>{
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('one',[file('x','<img onerror=x>.html')])]}:
            {status:'metadata_only',reason:'diff_work_limit',diff:'<script>danger</script>'};
          await WorkspaceProductivityActions.openChanges();await flush();
          assert.match($('changes-note').textContent,/비교 범위/);
          assert.doesNotMatch($('changes-note').textContent,/diff_work_limit/);
          assert.equal($('changes-file-name').textContent,'<img onerror=x>.html');
          assert.equal($('changes-content').children.length,0);
        })()""")

    def test_targeted_explorer_numbering_split_navigation_and_draft_only(self):
        self.run_case(r"""(async()=>{
          let closePanel, opener, saved, panel;
          setPanel=value=>panel=value;
          WorkspaceResultExplorer={openCustom:opts=>{
            assert.equal(opts.node,$('changes-review'));opener=opts.opener;closePanel=opts.onClose;
            return ()=>closePanel();
          }};
          saveDraft=()=>saved=$('prompt').value;
          const trigger=new Object(), calls=[];
          const row=(kind,beforeLine,afterLine,text)=>({kind,beforeLine,afterLine,text,ending:'\n'});
          const hunks=[
            {beforeStart:1,beforeCount:2,afterStart:1,afterCount:3,rows:[
              row('context',1,1,'  retained  '),row('remove',2,null,'old'),
              row('add',null,2,'<script>danger</script>'),row('add',null,3,'next')]},
            {beforeStart:19,beforeCount:1,afterStart:20,afterCount:1,rows:[
              row('remove',19,null,'partial value'),row('add',null,20,'new value')]}
          ];
          hunks[0].rows[3].pairedBeforeLine=2;
          hunks[1].rows[1].text='🔧 new value';hunks[1].rows[1].highlights=[[2,5]];
          api=async(path,body)=>{
            assert.equal(body,undefined);calls.push(path);
            if(path.startsWith('/api/changes?'))return {runs:[run('x',[file('first','other.py'),file('second','src/code.py')])]};
            return {status:'text',hunks,truncated:false};
          };
          const target={sessionId:'A',runId:'x',path:'C:\\fixture\\A\\src\\CODE.py',opener:trigger};
          await WorkspaceProductivityActions.openChanges(target);await flush();
          assert.equal(opener,trigger);assert.equal(panel,'results');assert.equal($('changes-dialog').open,false);
          assert.deepEqual(calls,['/api/changes?id=A&run=x','/api/changes/file?id=A&run=x&file=second']);
          assert.equal($('changes-file-name').textContent,'src/code.py');
          assert.equal($('changes-unified').attributes['aria-pressed'],'true');
          assert.equal($('changes-position').textContent,'1 / 2');
          const content=$('changes-content');
          assert.equal(content.querySelectorAll('.patch-remove')[0].children[0].textContent,2);
          assert.match(flatText(content),/<script>danger<\/script>/);
          $('changes-split').onclick();
          const hunk=content.querySelectorAll('.patch-hunk')[0];
          const pairs=hunk.querySelectorAll('.patch-pair');assert.equal(pairs.length,3);
          assert.match(pairs[1].children[0].className,/patch-blank/);
          assert.equal(pairs[1].children[1].children[0].textContent,2);
          assert.equal(pairs[2].children[0].children[0].textContent,2);
          assert.equal(pairs[2].children[1].children[0].textContent,3);
          assert.equal(content.querySelectorAll('.patch-edit')[0].textContent,'new');
          $('changes-next').onclick();assert.equal($('changes-position').textContent,'2 / 2');
          assert.equal($('changes-next').disabled,true);
          $('prompt').value='기존 초안';$('changes-question').onclick();
          assert.match(saved,/기존 초안\n\nsrc\/code.py/);assert.match(saved,/@@ -19,1 \+20,1 @@/);
          assert.match(saved,/\+🔧 new value/);assert.doesNotMatch(saved,/danger/);
          assert.equal(calls.length,2);assert.equal(document.activeElement,$('prompt'));
        })()""")

    def test_unavailable_exact_target_never_loads_a_different_file_or_run(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          api=async path=>{calls.push(path);assert.ok(path.startsWith('/api/changes?'));return {runs:[run('keep')]};};
          await WorkspaceProductivityActions.openChanges({sessionId:'wrong',runId:'keep',path:'report.html'});
          assert.equal(calls.length,0);
          await WorkspaceProductivityActions.openChanges({sessionId:'A',runId:'expired',path:'report.html'});
          assert.match($('changes-empty').textContent,/만료/);
          await WorkspaceProductivityActions.openChanges({sessionId:'A',runId:'keep',path:'C:/another/report.html'});
          assert.match($('changes-empty').textContent,/선택한 파일/);
          assert.equal($('changes-content').children.length,0);assert.equal(calls.length,2);
        })()""")

    def test_replaced_explorer_discards_pending_file_and_does_not_reopen(self):
        self.run_case(r"""(async()=>{
          let dismissed, reply;setPanel=()=>{};
          WorkspaceResultExplorer={openCustom:opts=>(dismissed=opts.onClose,()=>dismissed())};
          api=async path=>path.startsWith('/api/changes?')?{runs:[run('one')]}:new Promise(done=>reply=done);
          await WorkspaceProductivityActions.openChanges();
          dismissed();reply(answer('STALE'));await flush();
          assert.equal($('changes-content').children.length,0);assert.equal($('changes-run').children.length,0);
        })()""")

    def test_direct_branch_click_creates_once_without_preview_or_ai_dispatch(self):
        self.run_case(r"""(async()=>{
          active.lastRunId='finished';
          const calls=[];let created;
          api=async(path,body)=>{
            calls.push({path,body});
            return new Promise(resolve=>created=resolve);
          };
          $('branch-open').onclick();
          assert.equal($('branch-dialog').open,true);assert.equal($('branch-create').disabled,false);
          assert.equal(calls.length,0);
          const first=$('branch-create').onclick();
          assert.equal($('branch-create').disabled,true);assert.equal($('handoff-create').disabled,true);
          await $('branch-create').onclick();await $('handoff-create').onclick();
          assert.deepEqual(calls,[{path:'/api/session/branch',body:{id:'A'}}]);
          created({ok:true,session:child});await first;
          assert.equal(sessions.filter(row=>row.id==='child').length,1);
          assert.equal(selectedSessions.length,1);assert.equal(selectedSessions[0],'child');assert.equal(renderCount,1);
          assert.equal(sessions.find(row=>row.id==='child').messages,undefined);
          assert.equal(sessions.find(row=>row.id==='child').artifacts,undefined);
        })()""")

    def test_created_branch_retained_if_panel_closed_during_request(self):
        self.run_case(r"""(async()=>{
          let created;
          api=async(path,body)=>{
            assert.equal(path,'/api/session/branch');assert.deepEqual(body,{id:'A'});
            return new Promise(resolve=>created=resolve);
          };
          await WorkspaceProductivityActions.openBranch();
          const pending=$('branch-create').onclick();$('branch-close').onclick();
          created({ok:true,session:child});await pending;
          assert.equal(sessions.filter(row=>row.id==='child').length,1);
          assert.equal(renderCount,1);assert.equal(active.id,'A');
          assert.equal(selectedSessions.length,0);assert.equal(toasts.length,0);
          assert.equal($('branch-dialog').open,false);
        })()""")

    def test_created_branch_retained_without_switching_later_active_task(self):
        self.run_case(r"""(async()=>{
          let created;
          api=async(path,body)=>{
            assert.equal(path,'/api/session/branch');assert.deepEqual(body,{id:'A'});
            return new Promise(resolve=>created=resolve);
          };
          await WorkspaceProductivityActions.openBranch();const pending=$('branch-create').onclick();
          active={...active,id:'B'};WorkspaceProductivityActions.contextChanged();
          created({ok:true,session:child});await pending;
          assert.equal(sessions.filter(row=>row.id==='child').length,1);
          assert.equal(active.id,'B');assert.equal(selectedSessions.length,0);
        })()""")

    def test_created_branch_remains_in_list_if_opening_it_fails(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});return {session:child};};
          selectSession=async id=>{assert.equal(id,child.id);throw Error('선택 실패');};
          $('branch-open').onclick();await $('branch-create').onclick();
          assert.equal($('branch-dialog').open,false);assert.equal(active.id,'A');
          assert.equal(sessions.filter(row=>row.id===child.id).length,1);
          assert.match(toasts.at(-1),/업무 목록에서 열어/);
          await $('branch-create').onclick();
          assert.deepEqual(calls,[{path:'/api/session/branch',body:{id:'A'}}]);
        })()""")

    def test_closed_menu_and_busy_or_demo_states_never_create(self):
        self.run_case(r"""(async()=>{
          let calls=0;api=()=>{calls++;};
          await WorkspaceProductivityActions.openBranch();$('branch-cancel').onclick();
          await $('branch-create').onclick();assert.equal($('branch-dialog').open,false);
          for(const state of ['running','approval','question','starting']){
            active.state=state;WorkspaceProductivityActions.update();
            assert.equal($('branch-open').disabled,true);await WorkspaceProductivityActions.openBranch();
          }
          active.state='done';boot.demo=true;await WorkspaceProductivityActions.openBranch();
          boot.demo=false;sending=true;await WorkspaceProductivityActions.openBranch();
          assert.equal(calls,0);
        })()""")

    def test_meter_uses_root_counts_and_does_not_poll_or_show_unknown_data(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter');
          const calls=[];api=async path=>calls.push(path);
          active.lastRunId='turn';
          for(const [usedTokens,windowTokens] of [[1,0],[-1,200],[201,200],['10',200],[2.2,200]]){
            active.contextUsage={usedTokens,windowTokens};update();assert.equal(meter.hidden,true);
          }
          active.contextUsage={usedTokens:3271,windowTokens:1000000};update();
          assert.equal($('context-percent').textContent,'1% 미만');
          assert.equal($('context-remaining').textContent,'99% 초과 남음');
          assert.equal($('context-count').textContent,'3,271 / 1,000,000 토큰');
          active.contextUsage={usedTokens:92000,windowTokens:200000,percent:99};
          for(let i=0;i<500;i++)update();
          assert.equal(meter.hidden,false);assert.equal($('context-percent').textContent,'46%');
          assert.equal($('context-count').textContent,'92,000 / 200,000 토큰');
          assert.equal($('context-remaining').textContent,'54% 남음');
          assert.equal($('context-control').dataset.level,'normal');
          meter.dispatchEvent({type:'pointerenter',pointerType:'mouse',buttons:1});
          assert.equal($('context-panel').hidden,true);
          meter.dispatchEvent({type:'pointerenter',pointerType:'mouse'});
          assert.equal($('context-panel').hidden,false);
          active.kind='chat';update();
          assert.equal(meter.hidden,true);assert.equal($('context-panel').hidden,true);
          active.kind='work';active.contextUsage=null;update();
          assert.equal(meter.hidden,true);assert.deepEqual(calls,[]);
        })()""")

    def test_unknown_meter_offers_only_manual_check_and_rejects_stale_clicks(self):
        self.run_case(r"""(async()=>{
          let sends=0;
          canRequestContextUsage=()=>true;requestContextUsage=()=>sends++;
          const update=WorkspaceProductivityActions.update, check=$('context-check'), meter=$('context-meter');
          active.lastRunId='one';active.contextUsage={usedTokens:0,windowTokens:1000000};
          for(let i=0;i<500;i++)update();
          assert.equal(sends,0);assert.equal(meter.hidden,true);assert.equal(check.hidden,false);
          assert.equal($('context-control').hidden,false);
          pendingSelection='B';check.onclick();update();assert.equal(check.hidden,true);pendingSelection=null;
          update();active.lastRunId='two';check.onclick();assert.equal(sends,0);
          update();check.onclick();assert.equal(sends,1);
          active.contextUsage={usedTokens:16700,windowTokens:220000};update();
          assert.equal(check.hidden,true);assert.equal(meter.hidden,false);
          assert.equal($('context-percent').textContent,'8%');
          check.onclick();assert.equal(sends,1);
          active.contextUsage={usedTokens:95,windowTokens:100};update();
          assert.equal($('context-control').dataset.level,'high');
          active.contextUsage=null;active.id='B';update();
          assert.equal($('context-control').dataset.level,'normal');assert.equal(check.hidden,false);
          active.kind='chat';update();
          assert.equal($('context-control').hidden,true);assert.equal(check.hidden,true);
        })()""")

    def test_pending_meter_waits_once_then_allows_manual_check_and_late_reading(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter'), check=$('context-check');
          let sends=0, started=0, finish;
          setTimeout=(callback,ms)=>{assert.equal(ms,10000);finish=callback;return ++started;};
          canRequestContextUsage=()=>true;requestContextUsage=()=>sends++;
          active.lastRunId='one';active.contextPending=true;
          for(let i=0;i<500;i++)update();
          assert.equal(started,1);assert.equal(check.hidden,true);
          assert.equal(meter.hidden,false);assert.equal(meter.disabled,true);
          assert.equal($('context-percent').textContent,'확인 중');
          assert.equal(meter.attributes['aria-label'],'컨텍스트 사용량 확인 중');
          check.onclick();meter.onclick();assert.equal(sends,0);assert.equal($('context-panel').hidden,true);
          finish();
          for(let i=0;i<500;i++)update();
          assert.equal(started,1);assert.equal(active.contextPending,true);
          assert.equal(meter.hidden,true);assert.equal(check.hidden,false);assert.equal(sends,0);
          active.contextUsage={usedTokens:16700,windowTokens:220000};active.contextPending=false;update();
          assert.equal(check.hidden,true);assert.equal(meter.hidden,false);assert.equal(meter.disabled,false);
          assert.equal($('context-percent').textContent,'8%');assert.equal(sends,0);
        })()""")

    def test_pending_meter_releases_timer_on_reply_switch_and_ineligible_work(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter'), check=$('context-check');
          const timers=new Map();let started=0, sends=0;
          setTimeout=callback=>{timers.set(++started,callback);return started;};
          clearTimeout=id=>timers.delete(id);
          canRequestContextUsage=()=>active.state==='done';requestContextUsage=()=>sends++;
          active.contextPending=true;active.lastRunId='one';
          pendingSelection='B';update();assert.equal(started,0);
          pendingSelection=null;active.state='running';update();assert.equal(started,0);
          active.state='done';update();const stale=timers.get(1);
          active={...active,id:'B'};update();assert.equal(timers.size,1);assert.equal(timers.has(1),false);
          stale();assert.equal(check.hidden,true);assert.equal(meter.disabled,true);
          active.contextPending=false;update();assert.equal(timers.size,0);assert.equal(check.hidden,false);
          assert.equal(sends,0);check.onclick();assert.equal(sends,1);
          active.lastRunId='two';active.contextPending=true;update();
          assert.equal(timers.size,1);assert.equal(check.hidden,true);
          active.contextUsage={usedTokens:100,windowTokens:1000};active.contextPending=false;update();
          assert.equal(timers.size,0);assert.equal(meter.disabled,false);
          active.lastRunId='three';active.contextUsage=null;active.contextPending=true;update();
          contextCompacting=()=>true;update();assert.equal(timers.size,0);
          assert.equal($('context-percent').textContent,'압축 중');
          contextCompacting=()=>false;update();assert.equal($('context-percent').textContent,'확인 중');
          active=null;update();assert.equal(timers.size,0);assert.equal($('context-control').hidden,true);
        })()""")

    def test_meter_shows_rounded_command_totals_without_polling(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter');
          const calls=[];api=async path=>calls.push(path);
          active.lastRunId='report';
          active.contextUsage={usedTokens:16700,windowTokens:220000,estimated:true};
          for(let i=0;i<500;i++)update();
          assert.equal(meter.hidden,false);assert.equal($('context-percent').textContent,'8%');
          meter.dispatchEvent({type:'pointerenter',pointerType:'mouse'});
          assert.equal($('context-panel').hidden,false);
          assert.equal($('context-count').textContent,'약 16,700 / 220,000 토큰');
          assert.equal($('context-model').hidden,true);
          active.contextUsage.modelWindowTokens=1000000;update();
          assert.equal($('context-percent').textContent,'2%');
          assert.equal($('context-count').textContent,'약 16,700 / 1,000,000 토큰');
          assert.equal($('context-model').textContent,'자동 압축 기준 220,000 토큰');
          active.contextUsage.estimated=false;update();
          assert.equal($('context-count').textContent,'16,700 / 1,000,000 토큰');
          const recent=$('context-recent-auto');
          assert.equal(recent.hidden,true);
          active.contextCompacted=true;update();
          assert.equal(recent.hidden,true);
          active.contextAutoCompacted=true;update();
          assert.equal(recent.hidden,false);
          active.contextCompacted=false;update();
          assert.equal(recent.hidden,true);
          assert.deepEqual(calls,[]);
        })()""")

    def test_meter_uses_model_total_only_when_larger_than_the_session_window(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter');
          const calls=[];api=async path=>calls.push(path);
          active.lastRunId='one';
          active.contextUsage={usedTokens:85000,windowTokens:400000,modelWindowTokens:1000000};
          update();meter.dispatchEvent({type:'pointerenter',pointerType:'mouse'});
          assert.equal($('context-panel').hidden,false);
          assert.equal($('context-percent').textContent,'9%');
          assert.equal($('context-count').textContent,'85,000 / 1,000,000 토큰');
          assert.equal($('context-remaining').textContent,'91% 남음');
          assert.match(meter.attributes['aria-label'],/모델 전체 기준/);
          assert.equal($('context-basis').hidden,false);
          assert.equal($('context-model').textContent,'자동 압축 기준 400,000 토큰');
          for(const n of [undefined,400000,200000,'1000000',NaN]){
            active.contextUsage.modelWindowTokens=n;update();
            assert.equal($('context-percent').textContent,'21%');
            assert.equal($('context-count').textContent,'85,000 / 400,000 토큰');
            assert.equal($('context-remaining').textContent,'79% 남음');
            assert.equal($('context-basis').hidden,true);
            assert.equal($('context-model').hidden,true);
            assert.equal($('context-model').textContent,'');
            assert.equal($('context-notice-basis').hidden,true);
            assert.equal($('context-notice-model').hidden,true);
            assert.equal($('context-notice-model').textContent,'');
            assert.doesNotMatch(meter.attributes['aria-label'],/모델 전체 기준|자동 압축 기준/);
          }
          assert.deepEqual(calls,[]);
        })()""")

    def test_pending_first_answer_shows_full_model_limit_without_a_manual_command(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update,calls=[];
          api=async(path,body)=>calls.push(body);
          canRequestContextUsage=()=>true;requestContextUsage=()=>calls.push('/context');
          active.lastRunId='first';active.contextPending=true;update();
          assert.equal($('context-percent').textContent,'확인 중');
          active.contextUsage={usedTokens:16700,windowTokens:220000,modelWindowTokens:1000000};
          active.contextPending=false;update();await flush();
          assert.equal($('context-percent').textContent,'2%');
          $('context-meter').onclick();
          assert.equal($('context-count').textContent,'16,700 / 1,000,000 토큰');
          assert.equal($('context-model').textContent,'자동 압축 기준 220,000 토큰');
          assert.deepEqual(calls,[]);
        })()""")

    def test_small_auto_compact_window_does_not_trigger_model_warnings(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update,calls=[];
          api=async(path,body)=>calls.push(body);
          active.lastRunId='one';
          active.contextUsage={usedTokens:198000,windowTokens:1000000};update();
          // Stale session percentages must not override measured token counts.
          active.contextUsage={usedTokens:198000,windowTokens:220000,modelWindowTokens:1000000,percent:90};
          for(let i=0;i<100;i++)update();
          await flush();$('context-meter').onclick();
          assert.equal($('context-percent').textContent,'20%');
          assert.equal($('context-value').textContent,'20%');
          assert.equal($('context-remaining').textContent,'80% 남음');
          assert.equal($('context-ring').attributes['stroke-dasharray'],'19.8 100');
          assert.equal($('context-fill').style.width,'19.8%');
          assert.equal($('context-control').dataset.level,'normal');
          assert.equal($('context-panel').hidden,false);
          assert.equal($('context-count').textContent,'198,000 / 1,000,000 토큰');
          assert.equal($('context-model').textContent,'자동 압축 기준 220,000 토큰');
          assert.equal($('context-notice').hidden,true);
          assert.deepEqual(calls,[]);
        })()""")

    def test_live_context_views_are_local_and_preserve_warning_basis_and_actions(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter'), panel=$('context-panel');
          const calls=[];api=async path=>calls.push(path);
          globalThis.WorkspaceCustomizations={open:(kind,id)=>calls.push([kind,id])};
          Object.assign(active,{trusted:true,connection:{connected:true},lastRunId:'turn',
            contextUsage:{usedTokens:86000,windowTokens:220000,modelWindowTokens:1000000}});
          update();meter.onclick();assert.equal(panel.children.length,0);
          // A late response may add detail without changing any of the totals.
          active.contextUsage.breakdown={groups:{tools:62000,messages:18000,memory:720},
            files:[{name:'CLAUDE.md',scope:'project',tokens:720},{name:'CLAUDE.md',scope:'user',tokens:280}]};
          update();
          const details=panel.children[0], [counts,rules]=details.children, body=counts.children[1];
          assert.equal($('context-percent').textContent,'9%');
          assert.equal($('context-model').textContent,'자동 압축 기준 220,000 토큰');
          for (const section of [counts,rules]) {
            assert.equal(section.tagName,'DETAILS');assert.equal(section.open,false);
            assert.equal(section.firstElementChild.tagName,'SUMMARY');
            assert.equal(section.firstElementChild.firstElementChild.attributes['aria-hidden'],'true');
          }
          assert.match(flatText(counts.firstElementChild),/사용 항목.*토큰 수/);
          assert.match(flatText(rules.firstElementChild),/적용 지침.*참고하는 업무 규칙/);
          assert.match(flatText(body),/도구 정의.*62,000.*대화와 결과.*18,000/);
          assert.equal(body.children[0].children[1].children[0].style.width,100*62000/86000+'%');
          // Native details handles input. Refreshes must keep both sections and their focus.
          counts.open=rules.open=true;rules.firstElementChild.focus();
          for(let i=0;i<100;i++)update();
          assert.match(flatText(rules.children[1]),/CLAUDE.md.*업무 폴더.*720.*CLAUDE.md.*사용자 공통.*280/);
          assert.match(flatText(rules.children[1]),/규칙이 답변에 반영됐는지는 알 수 없어요/);
          const staleLink=body.children.at(-1);
          active.contextUsage.usedTokens=90000;update();
          assert.equal(body.children[0].children[1].children[0].style.width,100*62000/90000+'%');
          active.contextUsage.breakdown={...active.contextUsage.breakdown,
            files:[{name:'PROJECT.md',scope:'managed',tokens:800}],limited:true};
          update();staleLink.onclick();assert.deepEqual(calls,[]);
          assert.equal(details.children[0],counts);assert.equal(details.children[1],rules);
          assert.ok(counts.open&&rules.open);assert.equal(document.activeElement,rules.firstElementChild);
          assert.match(flatText(rules),/PROJECT.md.*조직 공통.*800.*일부 파일/);
          assert.doesNotMatch(flatText(rules),/CLAUDE.md/);
          rules.open=false;update();assert.ok(counts.open&&!rules.open);
          const link=body.children.at(-1);link.onclick();
          assert.deepEqual(calls,[['mcp','A']]);assert.equal(panel.hidden,true);
          assert.equal(details.children.length,0);
          meter.onclick();assert.equal(panel.hidden,false);
          assert.ok(details.children.every(section=>!section.open));
          active.connection.connected=false;update();
          assert.equal(details.hidden,true);assert.equal(details.children.length,0);
          assert.equal($('context-percent').textContent,'9%');
          active={...active,id:'B',connection:{connected:true},sessionId:'B',contextUsage:null};update();
          assert.equal(panel.hidden,true);link.onclick();
          assert.deepEqual(calls,[['mcp','A']]);
        })()""")

    def test_context_sections_clear_on_switch_and_never_display_file_paths_or_contents(self):
        self.run_case(r"""(async()=>{
          const actions=WorkspaceProductivityActions, meter=$('context-meter'), panel=$('context-panel');
          const calls=[];api=async path=>calls.push(path);
          Object.assign(active,{trusted:true,connection:{connected:true},lastRunId:'turn',
            contextUsage:{usedTokens:100,windowTokens:1000,breakdown:{files:[
              {name:'A.md',scope:'project',tokens:84,path:'C:/private/A.md',content:'secret text'},
              {name:'C:\\private\\ignore.md',scope:'user',tokens:1},
              {name:'/private/ignore.md',scope:'managed',tokens:3}
            ]}}});
          actions.update();meter.onclick();
          const details=panel.children[0];
          details.children[1].open=true;
          assert.match(flatText(details),/항목별 사용량을 확인할 수 없어요/);
          assert.match(flatText(details),/A.md.*업무 폴더.*84/);
          assert.doesNotMatch(flatText(details),/secret|private|ignore/);
          assert.deepEqual(actions.instructionNames(),['업무 폴더   A.md']);
          pendingSelection='B';actions.update();
          assert.equal(details.hidden,true);assert.equal(details.children.length,0);
          assert.deepEqual(actions.instructionNames(),[]);
          pendingSelection=null;actions.update();
          assert.equal(details.children[1].open,false);details.children[1].open=true;
          active={...active,id:'B',sessionId:'B',contextUsage:{usedTokens:100,windowTokens:1000,
            breakdown:{files:[{name:'B.md',scope:'auto',tokens:50}]}}};
          actions.update();
          assert.equal(panel.hidden,true);assert.equal(details.children.length,0);
          meter.onclick();assert.equal(details.children[1].open,false);
          assert.match(flatText(details),/B.md.*자동 기억/);assert.doesNotMatch(flatText(details),/A\.md/);
          active.trusted=false;actions.update();
          assert.equal(details.hidden,true);assert.deepEqual(calls,[]);
        })()""")

    def test_context_warning_hover_stays_inline_and_click_shows_available_details(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter'), panel=$('context-panel');
          const calls=[];api=async path=>{calls.push(path);return {show:true,contextNoticeShown:true};};
          Object.assign(active,{trusted:true,connection:{connected:true},lastRunId:'turn',
            contextUsage:{usedTokens:700,windowTokens:1000,breakdown:{groups:{messages:681},files:[]}}});
          update();await flush();
          meter.dispatchEvent({type:'pointerenter',pointerType:'mouse',buttons:0});
          assert.equal($('context-notice').dataset.detail,'true');assert.equal(panel.hidden,true);
          meter.onclick();assert.equal(panel.hidden,false);assert.match(flatText(panel),/대화를 압축/);
          const rules=panel.children[0].children[1];
          assert.equal(rules.open,false);rules.open=true;
          assert.match(flatText(rules),/지침 파일 목록을 받지 못했어요/);
          active.contextUsage=null;update();
          assert.equal(panel.hidden,true);assert.equal(flatText(panel).trim(),'');
          assert.deepEqual(calls,['/api/session/context-notice']);
        })()""")

    def test_model_thresholds_and_inline_details_use_model_totals(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update,calls=[];
          api=async(path,body)=>{
            calls.push(body.critical);
            return {show:true,contextNoticeShown:true,contextCriticalNoticeShown:body.critical};
          };
          const sample=async usedTokens=>{
            active.lastRunId='run'+usedTokens;
            active.contextUsage={usedTokens,windowTokens:950000,modelWindowTokens:1000000};
            update();await flush();
          };
          await sample(600000);
          assert.deepEqual(calls,[]);
          await sample(600001);
          assert.deepEqual(calls,[false]);
          assert.equal($('context-notice').dataset.critical,'false');
          assert.match($('context-notice-title').textContent,/60%/);
          await sample(799999);
          assert.equal($('context-control').dataset.level,'normal');
          await sample(800000);
          assert.equal($('context-control').dataset.level,'high');
          await sample(899999);
          assert.deepEqual(calls,[false]);
          await sample(900000);$('context-meter').onclick();
          assert.equal($('context-percent').textContent,'90%');
          assert.equal($('context-remaining').textContent,'10% 남음');
          assert.equal($('context-notice').dataset.critical,'true');
          assert.equal($('context-notice').dataset.detail,'true');
          assert.match($('context-notice-title').textContent,/10%/);
          assert.equal($('context-notice-basis').hidden,false);
          assert.equal($('context-notice-count').textContent,'900,000 / 1,000,000 토큰');
          assert.equal($('context-notice-model').textContent,'자동 압축 기준 950,000 토큰');
          assert.equal($('context-notice-fill').style.width,'90%');
          assert.equal($('context-panel').hidden,true);
          for(let i=0;i<100;i++)update();
          assert.deepEqual(calls,[false,true]);
        })()""")

    def test_same_turn_usage_refinement_preserves_visible_or_pending_warning(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update,replies=[];
          api=async()=>new Promise(done=>replies.push(done));
          active.lastRunId='one';active.contextUsage={usedTokens:61,windowTokens:100};update();
          active.contextUsage={usedTokens:61,windowTokens:80,modelWindowTokens:100};update();
          replies[0]({show:true,contextNoticeShown:true});await flush();
          assert.equal($('context-notice').hidden,false);
          assert.match($('context-notice-title').textContent,/61%/);
          assert.equal($('context-percent').textContent,'61%');
          assert.equal($('context-notice-model').textContent,'자동 압축 기준 80 토큰');
          active.contextUsage={usedTokens:61,windowTokens:75,modelWindowTokens:100};update();
          assert.equal($('context-notice').hidden,false);
          assert.match($('context-notice-title').textContent,/61%/);
          assert.equal($('context-percent').textContent,'61%');
          assert.equal($('context-notice-model').textContent,'자동 압축 기준 75 토큰');
          assert.equal(replies.length,1);
        })()""")

    def test_late_notice_ack_cannot_suppress_next_compaction_cycle(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, replies=[];
          api=async()=>new Promise(done=>replies.push(done));
          active.lastRunId='before';active.contextUsage={usedTokens:95,windowTokens:100};update();
          WorkspaceProductivityActions.resetContextNotices();
          active.contextUsage=null;update();
          active.lastRunId='after';active.contextUsage={usedTokens:95,windowTokens:100};update();
          assert.equal(replies.length,2);
          replies[0]({show:true,contextNoticeShown:true,contextCriticalNoticeShown:true});await flush();
          assert.equal($('context-notice').hidden,true);assert.ok(!active.contextCriticalNoticeShown);
          replies[1]({show:true,contextNoticeShown:true,contextCriticalNoticeShown:true});await flush();
          assert.equal($('context-notice').hidden,false);assert.equal(active.contextCriticalNoticeShown,true);
          WorkspaceProductivityActions.resetContextNotices();
          assert.equal($('context-notice').hidden,true);
        })()""")

    def test_compact_menu_checks_owner_and_pending_work_again_before_submit(self):
        self.run_case(r"""(async()=>{
          let sends=0;canCompactContext=()=>true;compactContext=()=>sends++;
          const update=WorkspaceProductivityActions.update, meter=$('context-meter');
          active.lastRunId='first';active.contextUsage={usedTokens:45,windowTokens:100};
          update();meter.onclick();assert.equal($('context-compact').disabled,false);
          pendingSelection='B';$('context-compact').onclick();pendingSelection=null;
          active.lastRunId='second';$('context-compact').onclick();update();
          assert.equal(sends,0);assert.equal($('context-panel').hidden,true);
          meter.onclick();$('context-compact').onclick();$('context-compact').onclick();
          assert.equal(sends,1);assert.equal($('context-panel').hidden,true);
          contextCompacting=()=>true;active.contextUsage=null;update();
          assert.equal(meter.disabled,true);assert.equal($('context-percent').textContent,'압축 중');
          assert.equal($('branch-open').disabled,true);
          contextCompacting=()=>false;update();assert.equal(meter.hidden,true);
        })()""")

    def test_warning_after_advisory_reuses_inline_actions_without_overlay(self):
        self.run_case(r"""(async()=>{
          const update=WorkspaceProductivityActions.update, meter=$('context-meter');
          const calls=[];let sent=0;
          canCompactContext=()=>true;compactContext=()=>sent++;
          api=async(path,body)=>{
            calls.push(body.critical);
            return {show:true,contextNoticeShown:true,contextCriticalNoticeShown:body.critical};
          };
          active.lastRunId='one';active.contextUsage={usedTokens:61,windowTokens:100};
          update();await flush();$('context-stay').onclick();
          active.lastRunId='two';active.contextUsage={usedTokens:80,windowTokens:100};update();
          assert.equal($('context-control').dataset.level,'high');assert.equal($('context-notice').hidden,true);
          active.lastRunId='three';active.contextUsage={usedTokens:90,windowTokens:100};
          update();await flush();meter.onclick();
          assert.equal($('context-notice').dataset.critical,'true');
          assert.equal($('context-notice').dataset.detail,'true');
          assert.match($('context-notice-title').textContent,/10%/);
          assert.equal($('context-panel').hidden,true);
          $('context-notice-compact').onclick();$('context-notice-compact').onclick();
          assert.equal(sent,1);assert.equal($('context-notice').hidden,true);
          active.lastRunId='four';active.contextUsage={usedTokens:98,windowTokens:100};update();
          assert.deepEqual(calls,[false,true]);
        })()""")

    def test_meter_handoff_reuses_summary_and_regular_continue_keeps_both_choices(self):
        self.run_case(r"""(async()=>{
          const calls=[];active.lastRunId='run';active.contextUsage={usedTokens:45,windowTokens:100};
          api=async(path,body)=>{calls.push(path);assert.deepEqual(body,{id:'A'});throw Error('summary unavailable');};
          WorkspaceProductivityActions.update();$('context-meter').onclick();
          const finish=$('context-handoff').onclick();$('context-handoff').onclick();await finish;
          assert.deepEqual(calls,['/api/session/continue']);
          assert.equal($('continuation-choices').hidden,true);
          assert.match($('handoff-status').textContent,/summary unavailable/);
          $('branch-dialog').close();$('branch-open').onclick();
          assert.equal($('continuation-choices').hidden,false);
          assert.equal($('branch-choice').hidden,false);assert.equal($('branch-create').disabled,false);
          assert.equal($('handoff-create').disabled,false);
        })()""")

    def test_context_notice_is_claimed_once_only_over_sixty_after_visible_work_completes(self):
        self.run_case(r"""(async()=>{
          let claims=0;
          active.lastRunId='finished';
          api=async(path,body)=>{
            assert.equal(path,'/api/session/context-notice');assert.deepEqual(body,{id:'A',critical:false,runId:'finished'});
            claims++;return {show:true,contextNoticeShown:true};
          };
          const update=WorkspaceProductivityActions.update;
          active.contextUsage={usedTokens:60,windowTokens:100,percent:60};
          for(let i=0;i<500;i++)update();
          active.contextUsage={usedTokens:62,windowTokens:100,percent:62};
          active.kind='chat';update();active.kind='work';
          active.state='running';update();active.state='done';
          document.hidden=true;update();document.hidden=false;
          assert.equal(claims,0);assert.equal($('context-notice').hidden,true);
          for(let i=0;i<500;i++)update();
          await flush();assert.equal(claims,1);assert.equal($('context-notice').hidden,false);
          assert.match($('context-notice-title').textContent,/62%/);
          $('context-stay').onclick();update();
          active={...active,lastRunId:'another'};update();
          assert.equal(claims,1);assert.equal($('context-notice').hidden,true);
        })()""")

    def test_delayed_notice_is_delivered_only_in_owning_work_and_click_starts_summary_once(self):
        self.run_case(r"""(async()=>{
          const source={...active,lastRunId:'finished',contextUsage:{usedTokens:62,windowTokens:100,percent:62}};
          active=source;const calls=[];let claim,finish;
          sessionMetadata=item=>({id:item.id,title:item.title,workspace:item.workspace});
          api=async(path,body)=>{
            calls.push(path);
            if(path.endsWith('context-notice')){
              assert.deepEqual(body,{id:'A',critical:false,runId:'finished'});
              return new Promise(done=>claim=done);
            }
            assert.deepEqual(body,{id:'A'});
            assert.equal(path,'/api/session/continue');return new Promise(done=>finish=done);
          };
          WorkspaceProductivityActions.update();active={id:'B',state:'idle'};
          WorkspaceProductivityActions.contextChanged();claim({show:true,contextNoticeShown:true});await flush();
          assert.equal($('context-notice').hidden,true);
          active={...source,contextNoticeShown:true};WorkspaceProductivityActions.update();
          assert.equal($('context-notice').hidden,false);
          const pending=$('context-continue').onclick();$('context-continue').onclick();
          assert.equal($('handoff-create').disabled,true);assert.match($('handoff-status').textContent,/정리/);
          assert.deepEqual(calls,['/api/session/context-notice','/api/session/continue']);
          finish({session:child});await pending;assert.deepEqual([...selectedSessions],['child']);
          assert.equal(sessions[0].messages,undefined);
        })()""")

    def test_handoff_reuse_validates_initial_and_last_destination_before_selecting(self):
        self.run_case(r"""(async()=>{
          active.messages=[{role:'user',text:'request'},{role:'assistant',text:'answer'}];
          sessionMetadata=item=>({...item});
          let next={...child,workspace:'C:/other'};
          api=async()=>({session:next,reused:true});
          $('branch-open').onclick();
          await $('handoff-create').onclick();
          assert.equal(active.id,'A');assert.equal(selectedSessions.length,0);
          assert.match($('handoff-status').textContent,/위치/);
          assert.ok($('handoff-status').textContent.includes(active.workspace));
          assert.ok($('handoff-status').textContent.includes(next.workspace));
          assert.equal($('handoff-status').dataset.error,'true');
          assert.equal($('branch-shared-note').hidden,true);
          next=child;
          selectSession=async(id,{canActivate})=>canActivate({...child,workspace:'C:/reconnected'});
          await $('handoff-create').onclick();
          assert.equal(active.id,'A');assert.equal(toasts.length,0);
          assert.equal($('branch-dialog').open,true);
          assert.equal($('branch-shared-note').hidden,true);
          assert.match($('handoff-status').textContent,/reconnected/);
          selectSession=async(id,{canActivate})=>canActivate(child);
          await $('handoff-create').onclick();
          assert.match(toasts.at(-1),/이전에 이어간 업무/);
        })()""")

    def test_folder_mismatch_replaces_shared_note_until_next_choice_or_reopen(self):
        self.run_case(r"""(async()=>{
          active.lastRunId='latest';
          const mismatch='이전에 이어간 업무의 폴더가 달라요.\n원본 폴더  C:/fixture/A\n연결된 폴더  D:/other';
          let rejectBranch;
          api=async path=>{
            if(path==='/api/session/continue')throw Error(mismatch);
            return new Promise((_,reject)=>rejectBranch=reject);
          };
          $('branch-open').onclick();
          assert.equal($('branch-shared-note').hidden,false);
          await $('handoff-create').onclick();
          assert.equal($('handoff-status').textContent,mismatch);
          assert.equal($('handoff-status').dataset.error,'true');
          assert.equal($('branch-shared-note').hidden,true);
          const pending=$('branch-create').onclick();
          assert.equal($('handoff-status').textContent,'');
          assert.equal($('branch-shared-note').hidden,false);
          assert.match($('branch-status').textContent,/만들고/);
          rejectBranch(Error('복사할 수 없어요.'));
          await pending;
          assert.equal($('branch-status').dataset.error,'true');
          assert.equal($('branch-shared-note').hidden,true);
          await $('handoff-create').onclick();
          assert.equal($('branch-status').textContent,'');
          assert.equal($('handoff-status').textContent,mismatch);
          $('branch-close').onclick();$('branch-open').onclick();
          assert.equal($('branch-shared-note').hidden,false);
          assert.equal($('handoff-status').textContent,'');
          assert.equal($('branch-status').textContent,'');
          assert.equal(active.id,'A');assert.equal(selectedSessions.length,0);
        })()""")

    def test_manual_handoff_without_meter_handles_failure_and_navigation(self):
        self.run_case(r"""(async()=>{
          active.messages=[{role:'user',text:'request'},{role:'assistant',text:'reply'}];
          const source=active,calls=[];let finish,retry=false;
          sessionMetadata=item=>({id:item.id,title:item.title,workspace:item.workspace});
          api=async(path,body)=>{
            calls.push(path);assert.equal(path,'/api/session/continue');assert.deepEqual(body,{id:'A'});
            if(!retry)throw Error('요약을 준비하지 못했어요.');
            return new Promise(done=>finish=done);
          };
          $('branch-open').onclick();assert.equal(calls.length,0);
          assert.equal($('branch-create').disabled,false);assert.equal($('handoff-create').disabled,false);
          await $('handoff-create').onclick();assert.equal(active,source);
          assert.match($('handoff-status').textContent,/준비하지 못/);assert.equal($('handoff-create').disabled,false);
          retry=true;const pending=$('handoff-create').onclick();
          assert.equal($('branch-create').disabled,true);await $('branch-create').onclick();
          active={id:'B',state:'idle'};WorkspaceProductivityActions.contextChanged();
          finish({session:child});await pending;
          assert.equal(active.id,'B');assert.equal(selectedSessions.length,0);assert.equal(sessions[0].id,child.id);
          assert.deepEqual(calls,['/api/session/continue','/api/session/continue']);
        })()""")

    def test_recovery_handoff_marks_retained_context_and_detaches_old_file_links(self):
        self.run_case(r'''(async()=>{
          let options;
          renderText=(node,text,settings)=>{node.textContent=text;options=settings;};
          active={...active,id:'recovered',sessionId:null,state:'idle',messages:[],handoff:{
            source:'app-history',sourceTaskId:'A',sourceTitle:'이전 업무',summary:'[예전 결과](report.html)'}};
          WorkspaceProductivityActions.update(false);
          assert.equal(options.workspaceDetached,true);
          assert.match($('handoff-origin-label').textContent,/앱에 남은 기록/);
          assert.equal($('handoff-origin').open,true);
          active={...active,id:'history-summary',handoff:{summaryMethod:'history-summary',sourceTaskId:'A',
            sourceTitle:'이전 업무',summary:'앱에 남은 내용을 요약했습니다.'}};
          WorkspaceProductivityActions.update(false);
          assert.equal(options.workspaceDetached,true);
          assert.match($('handoff-origin-label').textContent,/앱 대화 기록으로 만든 요약/);
          active={...active,id:'native-handoff',handoff:{sourceTaskId:'A',sourceTitle:'이전 업무',summary:'정상 인계'}};
          WorkspaceProductivityActions.update(false);
          assert.equal(options.workspaceDetached,false);
          assert.match($('handoff-origin-label').textContent,/이전 업무에서 가져온 요약/);
        })()''')

    def test_handoff_intro_shows_safe_summary_on_new_work_and_links_back(self):
        self.run_case(r"""(async()=>{
          let renders=0;renderText=(node,text)=>{renders++;node.textContent=text;};
          sessions=[{id:'A',title:'자료 검토'},{id:'B'}];
          active={...active,id:'B',sessionId:null,state:'idle',messages:[],handoff:{
            sourceTaskId:'A',sourceTitle:'자료 검토',summary:'## 진행한 일\n시료 확인\n## 결정 사항\nA 선택\n## 남은 일\n합계 검토'
          }};
          WorkspaceProductivityActions.update();WorkspaceProductivityActions.update();
          assert.equal(renders,1);assert.equal($('handoff-origin').hidden,false);
          assert.equal($('handoff-origin').open,true);assert.match($('handoff-summary').textContent,/합계 검토/);
          assert.match($('handoff-source-open').textContent,/자료 검토/);$('handoff-source-open').onclick();
          assert.equal(selectedSessions[0],'A');
          WorkspaceProductivityActions.update();assert.equal($('handoff-origin').hidden,true);
        })()""")

    def test_terminal_failed_records_allow_only_summary_after_connection_cleanup(self):
        self.run_case(r"""(async()=>{
          for(const state of ['error','stopped']){
            active={id:'A',title:'남은 업무',workspace:'C:/fixture/A',state,sessionId:'native-A',
              trusted:true,connectionStopped:true,stopState:'stopped',lastRunId:'run-A',
              messages:[{role:'user',text:'unfinished request'}]};
            sessions=[{...active}];WorkspaceProductivityActions.contextChanged();
            WorkspaceProductivityActions.update();
            assert.equal(WorkspaceProductivityActions.canBranch(),false);
            assert.equal($('branch-open').disabled,false);
            $('branch-open').onclick();assert.equal($('branch-dialog').open,true);
            assert.equal($('branch-create').disabled,true);assert.equal($('handoff-create').disabled,false);
            const calls=[];api=async(path)=>{calls.push(path);throw Error('fixture retry');};
            await $('branch-create').onclick();assert.equal(calls.length,0);
            await $('handoff-create').onclick();assert.deepEqual(calls,['/api/session/continue']);
            $('branch-dialog').close();
            for(const pending of [{connectionStopped:false},{stopState:'failed'},{stopState:'stopping'}]){
              const original={...active};Object.assign(active,pending);WorkspaceProductivityActions.update();
              assert.equal($('branch-open').disabled,true);$('branch-open').onclick();
              assert.equal($('branch-dialog').open,false);active=original;
            }
          }
        })()""")

    def test_palette_focuses_direct_branch_button_and_failure_can_be_retried(self):
        self.run_case(r"""(async()=>{
          const calls=[];const error='복사할 대화 기록을 찾을 수 없어요.';
          api=async(path,body)=>{
            calls.push({path,body});
            if(calls.length===1)throw Error(error);
            return {session:child};
          };
          await WorkspaceProductivityActions.openBranch();
          assert.equal(calls.length,0);assert.equal(document.activeElement,$('branch-create'));
          await $('branch-create').onclick();
          assert.equal($('branch-status').textContent,error);assert.equal($('branch-dialog').open,true);
          assert.equal($('branch-create').disabled,false);assert.equal(sessions.length,1);
          assert.equal(active.id,'A');assert.equal(selectedSessions.length,0);
          await $('branch-create').onclick();
          assert.equal(active.id,'child');assert.equal($('branch-dialog').open,false);
          assert.deepEqual(calls,Array(2).fill({path:'/api/session/branch',body:{id:'A'}}));
        })()""")


if __name__ == '__main__':
    unittest.main()
