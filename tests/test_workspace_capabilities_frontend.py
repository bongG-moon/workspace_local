"""Catalog interaction regressions using the shipped JS and a small DOM double.

All replies are synthetic. No browser, Claude process, profile, or network is used.
"""
from pathlib import Path
from html.parser import HTMLParser
import subprocess
import unittest

from test_workspace_frontend_state import HARNESS as BASE_HARNESS, NODE


ROOT = Path(__file__).resolve().parents[1]
CATALOG_SETUP = r"""
// Model the few extra DOM facilities used by the catalog, without executing HTML.
Object.defineProperty(Element.prototype, 'innerHTML', {
  set() { throw new Error('Catalog metadata must never become HTML'); }
});
const baseQuery = Element.prototype.querySelector;
Element.prototype.querySelector = function(selector) {
  if (selector !== '[data-count]') return baseQuery.call(this, selector);
  for (const child of this.children) {
    if (Object.hasOwn(child.attributes || {}, 'data-count')) return child;
    const nested = child.querySelector?.(selector);
    if (nested) return nested;
  }
  return null;
};
for (const type of ['skills', 'tools', 'mcp', 'commands']) {
  const count = new Element('span'); count.setAttribute('data-count', type);
  get(`capabilities-${type}-tab`).append(count);
}
get('capabilities-summary').hidden = true;
// Selection refresh timers run on the next event-loop turn; process timers stay
// dormant unless a scenario installs an explicit fake clock.
context.setTimeout = (fn, delay) => delay === 200 ? setImmediate(fn) : 1;
context.clearTimeout = handle => { if (handle !== 1) clearImmediate(handle); };
context.flush = () => new Promise(resolve => setImmediate(resolve));
context.flatText = function flatText(node) {
  return [node.textContent || '', ...(node.children || []).map(flatText)].join(' ');
};
const descriptionObservers=[];
context.descriptionObservers=descriptionObservers;
context.ResizeObserver=class {
  constructor(callback){this.callback=callback;this.targets=new Set();descriptionObservers.push(this);}
  observe(node){this.targets.add(node);}
  disconnect(){this.targets.clear();}
};
context.getComputedStyle=()=>({lineHeight:'21px'});
context.requestAnimationFrame=callback=>setImmediate(callback);
context.cancelAnimationFrame=clearImmediate;
context.measureDescriptions=async(width=320)=>{
  for(const observer of descriptionObservers){
    const entries=[...observer.targets].map(target=>{
      target.scrollHeight=target.textContent.length>100?168:21;
      return {target,contentRect:{width}};
    });
    observer.callback(entries);
  }
  await context.flush();
};
vm.runInContext(fs.readFileSync(process.argv[4], 'utf8'), context, {filename:'capabilities.js'});
const scenario=process.argv[3];
"""
HARNESS = BASE_HARNESS.replace("const scenario=process.argv[3];", CATALOG_SETUP)
FIXTURE = r"""
const fixture = (id, options = {}) => ({
  schemaVersion:1, sessionId:id, workspace:'C:\\fixture\\' + id,
  status:options.status || 'live', notice:'목록 ' + id,
  runtime:{state:options.state || 'live', model:'synthetic-model', groups:{
    skills:{reported:true,items:[{name:id + '-skill',description:'설명 ' + id,invocation:'/test:' + id}]},
    tools:{reported:true,items:[{name:'Read',description:'',kind:'builtin'}]},
    mcp:{reported:true,items:[{name:'synthetic-server',status:'connected',description:''}]},
    commands:{reported:true,items:[{name:'test-command',description:'원본 명령',invocation:'/test-command'}]},
    ...(options.groups || {})
  }},
  installed:options.installed || {state:'discovered',skills:[],limited:false,notice:'설치 발견은 실행 증거가 아닙니다.'},
  warnings:[]
});
active = {id:'A', title:'업무 A', workspace:'C:\\fixture\\A', state:'idle', trusted:true};
sessions = [{...active}];
const modern = (id, options = {}) => ({...fixture(id, options), schemaVersion:2,
  context:{scope: id ? 'folder' : 'common', workspace:id ? 'C:\\fixture\\' + id : null}});
"""


@unittest.skipUnless(NODE, "Node.js is required for catalog UI state checks")
class WorkspaceCapabilitiesFrontendTests(unittest.TestCase):
    def test_description_expansion_survives_refresh_without_leaking_catalog_contexts(self):
        self.run_case(r"""(async()=>{
          sessions.push({id:'B',title:'업무 B',workspace:'C:/fixture/B',state:'idle'});
          const description='사용자가 전체 내용을 읽을 수 있어야 하는 긴 설명 '.repeat(20);
          const item={name:'report',invocation:'report',candidateId:'candidate-1',description,source:'user',scope:'user'};
          api=async()=>modern('A',{installed:{state:'discovered',skills:[item]},
            groups:{skills:{reported:false,items:[]},tools:{reported:false,items:[]}}});
          WorkspaceCapabilities.open();await flush();await measureDescriptions();
          const first=$('capabilities-list').querySelector('.capability-description-toggle');
          assert.ok(first);assert.equal(first.attributes['aria-expanded'],'false');assert.equal(first.hidden,false);
          first.onclick();
          await $('capabilities-refresh').onclick();
          const refreshed=$('capabilities-list').querySelector('.capability-description-toggle');
          assert.equal(refreshed.attributes['aria-expanded'],'true');
          assert.equal($('capabilities-list').querySelector('.capability-description').textContent,description);
          assert.equal($('capabilities-list').querySelector('.capability-details'),null);
          assert.equal($('capabilities-tools-tab').querySelector('[data-count]').hidden,true);
          assert.match($('capabilities-tools-tab').attributes['aria-label'],/연결 확인|미제공/);
          $('capabilities-folder').value='B';$('capabilities-folder').onchange();await flush();
          assert.equal($('capabilities-list').querySelector('.capability-description-toggle').attributes['aria-expanded'],'false');
          WorkspaceCapabilities.close();
          assert.equal(descriptionObservers[0].targets.size,0);
        })()""")

    def test_cards_show_each_description_command_origin_and_scope_only_once(self):
        self.run_case(r"""(async()=>{
          const short={name:'short',invocation:'tool:short',candidateId:'short',description:'짧은 설명',
            source:'plugin',pluginNamespace:'tool',originLabel:'플러그인 tool',scope:'user',scopeLabel:'공통'};
          const long={...short,name:'long',invocation:'tool:long',candidateId:'long',description:'아주 긴 설명 '.repeat(50)};
          api=async()=>modern('A',{installed:{state:'discovered',skills:[short,long]},groups:{skills:{reported:false,items:[]}}});
          WorkspaceCapabilities.open();await flush();await measureDescriptions();
          const cards=$('capabilities-list').children[0].children[1].children;
          const text=flatText(cards[0]);
          for(const once of ['짧은 설명','/tool:short','플러그인 tool','범위: 공통','설치에서 확인'])assert.equal(text.split(once).length-1,1);
          assert.equal(cards[0].querySelector('.capability-description-toggle').hidden,true);
          assert.equal(cards[1].querySelector('.capability-description-toggle').hidden,false);
          const toggle=cards[1].querySelector('.capability-description-toggle');toggle.onclick();
          assert.equal(cards[1].querySelector('.capability-description').classList.contains('is-expanded'),true);
          assert.equal(toggle.textContent,'접기');toggle.onclick();assert.equal(toggle.textContent,'더 보기');
          WorkspaceCapabilities.close();
        })()""")

    def test_text_events_do_not_recompute_catalog_but_connection_events_do(self):
        self.run_case(r"""(async()=>{
          api=async()=>modern('A');WorkspaceCapabilities.open();await flush();
          const original=WorkspaceCapabilities.contextChanged;let changes=0;
          WorkspaceCapabilities.contextChanged=(...args)=>{changes++;return original(...args);};
          renderDelta=()=>{};
          $('prompt').value='보존할 초안';attachments=['keep.csv'];
          for(let i=0;i<500;i++)handleEvent({type:'assistant_delta',data:{text:'응답',messageId:'M',index:0}});
          assert.equal(changes,0);assert.equal($('prompt').value,'보존할 초안');assert.equal(attachments[0],'keep.csv');
          handleEvent({type:'connection_idle',data:{connection:{connected:false}}});
          assert.equal(changes,1);WorkspaceCapabilities.close();
        })()""")

    def test_folder_cache_reuses_unchanged_order_and_invalidates_navigation_changes(self):
        self.run_case(r"""(async()=>{
          sessions.push({id:'B',title:'업무 B',workspace:'C:/fixture/B',updated:2});
          api=async()=>modern('A');WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          const option=$('capabilities-folder').children[1];
          const originalSort=Array.prototype.sort;let sorts=0;
          Array.prototype.sort=function(...args){sorts++;return originalSort.apply(this,args);};
          try {
            for(let i=0;i<100;i++)WorkspaceCapabilities.contextChanged();
            assert.equal(sorts,0);assert.equal($('capabilities-folder').children[1],option);
            sessions[1].workspace='D:/changed';WorkspaceCapabilities.contextChanged();await flush();
            assert.ok(sorts>0);assert.ok($('capabilities-folder').children.some(row=>row.value==='D:/changed'));
            sorts=0;sessions[1].connectionState='live';WorkspaceCapabilities.contextChanged();await flush();
            assert.ok(sorts>0,'live source changes must invalidate cached connection preference');
            sessions=sessions.filter(row=>row.id!=='B');WorkspaceCapabilities.contextChanged();await flush();
            assert.ok(!$('capabilities-folder').children.some(row=>row.value==='D:/changed'));
          } finally {Array.prototype.sort=originalSort;WorkspaceCapabilities.close();}
        })()""")

    def test_catalog_opens_on_skills_and_auto_connects_once_for_all_tabs(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,connects=0,live=false;
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};
          globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          api=async(path,body)=>{
            if(path.startsWith('/api/session'))return {...active,connection:{connected:live}};
            if(path==='/api/connect'){connects++;live=true;return {connection:{connected:true}};}
            return modern('A',{state:live?'live':'none',status:live?'live':'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();await tick();assert.equal(connects,1);
          $('capabilities-tools-tab').onclick();$('capabilities-mcp-tab').onclick();await tick();
          assert.equal(connects,1);
          $('capabilities-commands-tab').onclick();await tick();assert.equal(connects,1);
          WorkspaceCapabilities.close();await tick();assert.equal(connects,1);
        })()""")

    def test_auto_connection_authorizes_only_selected_folder_without_prompt_or_request(self):
        self.run_case(r"""(async()=>{
          let callback;const calls=[];
          globalThis.setTimeout=fn=>{callback=fn;return 1;};globalThis.clearTimeout=()=>{callback=null;};
          confirmAction=async()=>{throw Error('Catalog selection already authorizes connection');};
          $('prompt').value='유지할 질문';attachments=['keep.csv'];
          api=async(path,body)=>{
            calls.push({path,body});
            if(path.startsWith('/api/session'))return {...active,trusted:false};
            if(path==='/api/connect')return {connection:{connected:true}};
            return modern('A',{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();callback();await flush();await flush();
          assert.deepEqual(calls.filter(row=>row.body),[
            {path:'/api/trust',body:{id:'A',trusted:true}},
            {path:'/api/connect',body:{id:'A',catalog:true,automatic:true}}
          ]);
          assert.equal($('prompt').value,'유지할 질문');assert.equal(attachments[0],'keep.csv');
          assert.equal(active.id,'A');assert.equal(active.permissionModeOverride,undefined);
          WorkspaceCapabilities.close();
        })()""")

    def test_switching_context_before_debounce_does_not_connect_old_task(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0;const connected=[];
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B',state:'idle',trusted:true});
          api=async(path,body)=>{
            if(path.startsWith('/api/session'))return {id:'B',trusted:true,state:'idle'};
            if(path==='/api/connect'){connected.push(body.id);return {connection:{connected:true}};}
            return modern(path.includes('id=B')?'B':'A',{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();
          $('capabilities-folder').value='B';await $('capabilities-folder').onchange();
          for(let round=0;round<2;round++){const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();}
          assert.deepEqual(connected,['B']);WorkspaceCapabilities.close();
        })()""")


    def test_folder_choice_on_skills_refreshes_all_runtime_groups_without_button(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0;const calls=[],live=new Set(['A']);
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B',state:'idle',trusted:true});
          api=async(path,body)=>{
            calls.push({path,body});const id=new URLSearchParams(path.split('?')[1]).get('id');
            if(path.startsWith('/api/session'))return {id,trusted:true,state:'idle',connection:{connected:live.has(id)}};
            if(path==='/api/connect'){live.add(body.id);return {connection:{connected:true}};}
            return modern(id,{state:live.has(id)?'live':'none',status:live.has(id)?'live':'awaiting-runtime',groups:{
              tools:{reported:live.has(id),items:live.has(id)?[{name:id+'-tool'}]:[]},
              mcp:{reported:live.has(id),items:live.has(id)?[{name:id+'-server',status:'connected'}]:[]},
              commands:{reported:live.has(id),items:live.has(id)?[{name:id+'-command',invocation:'/cmd-'+id}]:[]}
            }});
          };
          WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();
          $('capabilities-folder').value='C:\\fixture\\B';$('capabilities-folder').onchange();
          await tick();await tick();
          assert.deepEqual(calls.filter(x=>x.body).map(x=>x.body),[{id:'B',catalog:true,automatic:true}]);
          const count=calls.length;
          for(const [tab,text] of [['tools','B-tool'],['mcp','B-server'],['commands','/cmd-B']]){
            $('capabilities-'+tab+'-tab').onclick();await tick();assert.ok(flatText($('capabilities-list')).includes(text));
          }
          assert.equal(calls.length,count);assert.equal(active.id,'A');assert.equal(timers.size,0);WorkspaceCapabilities.close();
        })()""")

    def test_explicit_context_reselection_retries_failure_without_passive_retry_loop(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,attempts=0,live=false;
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B',state:'idle',trusted:true});
          api=async(path,body)=>{
            const id=new URLSearchParams(path.split('?')[1]).get('id');
            if(path.startsWith('/api/session'))return {id,trusted:true,state:'idle'};
            if(path==='/api/connect'){attempts++;if(attempts===1)throw Error('temporary failure');live=true;return {connection:{connected:true}};}
            return modern(id,{state:id==='B'||live?'live':'none',status:id==='B'||live?'live':'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();await tick();assert.equal(attempts,1);
          $('capabilities-mcp-tab').onclick();await tick();assert.equal(attempts,1);
          $('capabilities-skills-tab').onclick();
          $('capabilities-folder').value='B';$('capabilities-folder').onchange();await tick();
          $('capabilities-folder').value='A';$('capabilities-folder').onchange();await tick();await tick();
          assert.equal(attempts,2);assert.equal(timers.size,0);WorkspaceCapabilities.close();
        })()""")

    def test_switching_to_skills_during_lookup_keeps_selected_context_preparation(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,finish,connects=0,live=false;
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          api=async(path,body)=>{
            if(path.startsWith('/api/session'))return new Promise(resolve=>finish=resolve);
            if(path==='/api/connect'){connects++;live=true;return {connection:{connected:true}};}
            return modern('A',{state:live?'live':'none',status:live?'live':'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-mcp-tab').onclick();await tick();
          $('capabilities-skills-tab').onclick();finish({...active,trusted:true});await flush();await tick();
          assert.equal(connects,1);assert.equal(timers.size,0);WorkspaceCapabilities.close();
        })()""")

    def test_plain_labels_explain_distinct_kinds_without_changing_reported_names(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});return modern('A');};
          WorkspaceCapabilities.open();await flush();
          assert.equal($('chat-title').textContent,'스킬과 기능');
          assert.match($('capabilities-kind-description').textContent,/업무 절차/);
          for(const [type,label,meaning,canonical] of [
            ['tools','실행 기능','동작','Read'],
            ['mcp','연결된 기능(MCP)','연결하는 기능','synthetic-server'],
            ['commands','빠른 요청(/명령)','/이름','/test-command']]){
            $('capabilities-'+type+'-tab').onclick();
            assert.ok($('capabilities-'+type+'-tab').attributes['aria-label'].startsWith(label+' · '));
            assert.ok($('capabilities-kind-description').textContent.includes(meaning));
            assert.ok(flatText($('capabilities-list')).includes(canonical));
          }
          assert.match($('capabilities-kind-description').textContent,/입력창에서/);
          assert.match($('capabilities-installed-note').textContent,/자동으로 요청을 보내지/);
          assert.equal(calls.length,1);assert.equal(calls[0].body,undefined);
        })()""")

    def test_static_catalog_labels_and_description_match_dynamic_ui(self):
        html = (ROOT / 'local_app/web/index.html').read_text(encoding='utf-8')
        for kind, label in (('tools', '실행 기능'), ('mcp', '연결된 기능(MCP)'),
                            ('commands', '빠른 요청(/명령)')):
            self.assertIn(f'data-capability-kind="{kind}">{label}<span', html)
        self.assertIn('aria-describedby="capabilities-kind-description"', html)
        self.assertIn('aria-label="앱 기능과 업무 검색"', html)

    def test_common_catalog_prefers_live_connection_until_user_explicitly_chooses(self):
        self.run_case(r"""(async()=>{
          sessions.push({id:'B',title:'진행했던 업무',workspace:'C:\\fixture\\B',state:'done',connectionState:'live'});
          const calls=[];api=async(path)=>{calls.push(path);return modern('B');};
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-folder').value,'B');
          assert.equal(calls[0],'/api/capabilities?scope=common&id=B');
          $('capabilities-folder').value='A';await $('capabilities-folder').onchange();
          WorkspaceCapabilities.contextChanged();
          assert.equal($('capabilities-folder').value,'A');
        })()""")

    def test_catalog_prepare_connects_selected_trusted_task_without_prompt_or_task_switch(self):
        self.run_case(r"""(async()=>{
          sessions.push({id:'B',title:'연결 업무',workspace:'C:\\fixture\\B',state:'idle'});
          const calls=[];api=async(path,body)=>{
            calls.push({path,body});
            if(path==='/api/session?id=B')return {id:'B',trusted:true,state:'idle'};
            if(path==='/api/connect')return {ok:true,connection:{connected:true}};
            return modern('B');
          };
          WorkspaceCapabilities.open();await flush();
          $('capabilities-folder').value='B';await $('capabilities-folder').onchange();
          await $('capabilities-connect').onclick();
          assert.deepEqual(calls.filter(x=>x.body),[{path:'/api/connect',body:{id:'B',catalog:true}}]);
          assert.equal(active.id,'A');assert.equal(active.state,'idle');
          assert.equal(sessions.find(x=>x.id==='B').connectionState,'live');
          assert.equal($('capabilities-connect').disabled,false);
        })()""")

    def test_manual_catalog_retry_authorizes_selected_folder_without_redundant_modal(self):
        self.run_case(r"""(async()=>{
          const calls=[];confirmAction=async()=>{throw Error('No second confirmation for catalog retry');};
          api=async(path,body)=>{calls.push({path,body});return path.startsWith('/api/session?')?
            {...active,trusted:false}:modern('A');};
          WorkspaceCapabilities.open();await flush();
          await $('capabilities-connect').onclick();
          assert.deepEqual(calls.filter(x=>x.body),[{path:'/api/trust',body:{id:'A',trusted:true}},
            {path:'/api/connect',body:{id:'A',catalog:true}}]);
          assert.equal($('capabilities-connect').disabled,false);
        })()""")

    def test_late_preparation_never_replaces_another_active_task_connection(self):
        self.run_case(r"""(async()=>{
          let resolve;api=async(path)=>path==='/api/session?id=A'?{...active,trusted:true}:
            path==='/api/connect'?new Promise(r=>resolve=r):modern('A');
          WorkspaceCapabilities.open();await flush();
          const pending=$('capabilities-connect').onclick();await flush();
          WorkspaceCapabilities.close();active={id:'B',title:'새 업무',state:'idle',workspace:'C:\\B',connection:{model:'B-model'}};
          resolve({ok:true,connection:{connected:true,model:'A-model'}});await pending;
          assert.equal(active.connection.model,'B-model');
          assert.equal(WorkspaceCapabilities.isOpen(),false);
        })()""")

    def test_rapid_folder_choices_scan_and_connect_only_the_final_context(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0;const calls=[],live=new Set();
          globalThis.setTimeout=(fn,delay)=>{timers.set(++serial,{fn,delay});return serial;};
          globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const item of pending)item.fn();await flush();await flush();};
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B'}, {id:'C',title:'C',workspace:'C:\\fixture\\C'});
          api=async(path,body)=>{
            calls.push({path,body});const id=new URLSearchParams(path.split('?')[1]).get('id');
            if(path.startsWith('/api/session'))return {id,trusted:false,state:'idle'};
            if(path==='/api/connect'){live.add(body.id);return {connection:{connected:true}};}
            if(path==='/api/trust')return {};
            return modern(id,{state:live.has(id)?'live':'none',status:live.has(id)?'live':'awaiting-runtime',groups:{tools:{reported:true,items:[{name:id+'-tool'}]}}});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();
          for(let i=0;i<20;i++){
            $('capabilities-folder').value=i===19?'C':i%2?'A':'B';$('capabilities-folder').onchange();
          }
          assert.equal(calls.length,1);assert.equal(timers.size,1);
          await tick();assert.equal(calls.length,2);assert.match(calls[1].path,/id=C$/);
          await tick();assert.deepEqual(calls.filter(row=>row.body).map(row=>[row.path,row.body.id]),[['/api/trust','C'],['/api/connect','C']]);
          assert.match(flatText($('capabilities-list')),/C-tool/);
          assert.equal(timers.size,0);WorkspaceCapabilities.close();
        })()""")

    def test_inflight_connection_finishes_before_latest_selection_prepares(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,finishA,inflight=0,peak=0;const connected=[],live=new Set();
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B'}, {id:'C',title:'C',workspace:'C:\\fixture\\C'});
          api=async(path,body)=>{
            const id=new URLSearchParams(path.split('?')[1]).get('id');
            if(path.startsWith('/api/session'))return {id,trusted:true,state:'idle'};
            if(path==='/api/connect'){
              connected.push(body.id);inflight++;peak=Math.max(peak,inflight);
              if(body.id==='A')await new Promise(resolve=>finishA=resolve);
              inflight--;live.add(body.id);return {connection:{connected:true,model:body.id}};
            }
            return modern(id,{state:live.has(id)?'live':'none',status:live.has(id)?'live':'awaiting-runtime',groups:{tools:{reported:true,items:[{name:id+'-tool'}]}}});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();await tick();
          assert.deepEqual(connected,['A']);
          $('capabilities-folder').value='B';$('capabilities-folder').onchange();
          $('capabilities-folder').value='C';$('capabilities-folder').onchange();await tick();await tick();
          assert.deepEqual(connected,['A']);assert.match(flatText($('capabilities-list')),/C-tool/);
          finishA();await flush();await tick();
          assert.deepEqual(connected,['A','C']);assert.equal(peak,1);assert.equal(active.id,'A');
          assert.match(flatText($('capabilities-list')),/C-tool/);assert.doesNotMatch(flatText($('capabilities-list')),/A-tool|B-tool/);
          assert.equal(timers.size,0);WorkspaceCapabilities.close();
        })()""")

    def test_selection_change_during_trust_wait_does_not_start_old_cli(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,finishTrust;const connected=[];
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          sessions.push({id:'B',title:'B',workspace:'C:\\fixture\\B'});
          api=async(path,body)=>{
            const id=new URLSearchParams(path.split('?')[1]).get('id');
            if(path.startsWith('/api/session'))return {id,trusted:false,state:'idle'};
            if(path==='/api/trust'&&body.id==='A')return new Promise(resolve=>finishTrust=resolve);
            if(path==='/api/connect'){connected.push(body.id);return {connection:{connected:true}};}
            return modern(id,{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();await tick();
          $('capabilities-folder').value='B';$('capabilities-folder').onchange();await tick();await tick();
          finishTrust({});await flush();await tick();
          assert.deepEqual(connected,['B']);WorkspaceCapabilities.close();
        })()""")

    def test_closing_while_lookup_pending_does_not_trust_or_connect(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,finishLookup;const writes=[];
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          api=async(path,body)=>{
            if(body)writes.push(path);
            if(path.startsWith('/api/session'))return new Promise(resolve=>finishLookup=resolve);
            return modern('A',{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();await tick();
          WorkspaceCapabilities.close();finishLookup({...active,trusted:false});await flush();await tick();
          assert.deepEqual(writes,[]);
          WorkspaceCapabilities.close();WorkspaceCapabilities.open();await flush();
          $('capabilities-folder').value='A';$('capabilities-folder').onchange();WorkspaceCapabilities.close();await tick();
          assert.deepEqual(writes,[]);assert.equal(timers.size,0);
        })()""")

    def test_automatic_capacity_failure_does_not_loop_or_stop_work_and_manual_retry_remains(self):
        self.run_case(r"""(async()=>{
          const timers=new Map();let serial=0,connects=0;const writes=[];
          globalThis.setTimeout=fn=>{timers.set(++serial,fn);return serial;};globalThis.clearTimeout=id=>timers.delete(id);
          const tick=async()=>{const pending=[...timers.values()];timers.clear();for(const fn of pending)fn();await flush();await flush();};
          confirmAction=()=>{throw Error('Automatic capacity failure must not open replacement UI');};
          api=async(path,body)=>{
            if(body)writes.push({path,body});
            if(path.startsWith('/api/session'))return {...active,trusted:true,state:'idle'};
            if(path==='/api/connect'){connects++;if(body.automatic)throw Error('연결 한도입니다. 다시 확인해 주세요.');return {connection:{connected:true}};}
            return modern('A',{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();await tick();
          assert.equal(connects,1);assert.match($('capabilities-status').textContent,/연결 한도/);
          assert.match($('capabilities-overview').textContent,/연결 확인 필요/);
          assert.equal($('capabilities-warning').hidden,false);
          assert.match($('capabilities-warning').textContent,/연결 한도.*조회 정보/);
          for(const type of ['mcp','commands','tools']){$('capabilities-'+type+'-tab').onclick();await tick();}
          assert.equal(connects,1);assert.equal(timers.size,0);
          await $('capabilities-connect').onclick();assert.equal(connects,2);
          assert.ok(writes.every(row=>row.path==='/api/connect'));assert.equal(writes[0].body.automatic,true);
          assert.equal(writes[1].body.automatic,undefined);WorkspaceCapabilities.close();
        })()""")

    def test_duplicate_refreshes_share_one_inflight_read_and_live_tabs_reuse_payload(self):
        self.run_case(r"""(async()=>{
          const calls=[];let finish;
          api=(path,body,signal)=>{calls.push({path,body,signal});return new Promise(resolve=>finish=resolve);};
          WorkspaceCapabilities.open();const first=$('capabilities-refresh').onclick(),second=$('capabilities-refresh').onclick();
          assert.equal(first,second);assert.equal(calls.length,1);assert.equal(calls[0].signal.aborted,false);
          finish(modern('A'));await first;await flush();
          for(let i=0;i<30;i++)$('capabilities-'+['tools','mcp','commands','skills'][i%4]+'-tab').onclick();
          assert.equal(calls.length,1);assert.equal($('capabilities-refresh').disabled,false);WorkspaceCapabilities.close();
        })()""")

    def test_successful_prepare_supersedes_inflight_pre_connection_snapshot(self):
        self.run_case(r"""(async()=>{
          let timer,finishConnect,oldReply,oldSignal,reads=0,live=false;
          globalThis.setTimeout=fn=>{timer=fn;return 1;};globalThis.clearTimeout=()=>{timer=null;};
          api=async(path,body,signal)=>{
            if(path.startsWith('/api/session'))return {...active,trusted:true,state:'idle'};
            if(path==='/api/connect'){await new Promise(resolve=>finishConnect=resolve);live=true;return {connection:{connected:true}};}
            reads++;
            if(reads===2){oldSignal=signal;return new Promise(resolve=>oldReply=resolve);}
            return modern('A',{state:live?'live':'none',status:live?'live':'awaiting-runtime',
              groups:{tools:{reported:live,items:live?[{name:'fresh-tool'}]:[]}}});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();timer();await flush();
          const stale=$('capabilities-refresh').onclick();assert.equal(reads,2);
          finishConnect();await flush();await flush();
          assert.equal(reads,3);assert.equal(oldSignal.aborted,true);
          assert.match(flatText($('capabilities-list')),/fresh-tool/);
          oldReply(modern('A',{state:'none',status:'awaiting-runtime',groups:{tools:{reported:false,items:[]}}}));await stale;
          assert.match(flatText($('capabilities-list')),/fresh-tool/);
          assert.equal($('capabilities-tools-tab').querySelector('[data-count]').textContent,'1');WorkspaceCapabilities.close();
        })()""")

    def test_general_chat_is_not_a_catalog_connection_candidate(self):
        self.run_case(r"""(async()=>{
          active={id:'chat',kind:'chat',title:'일반 대화',workspace:'C:\\managed-chat',state:'idle'};
          sessions=[{...active},{id:'work',kind:'work',title:'업무',workspace:'C:\\work'}];
          const calls=[];api=async(path,body)=>{calls.push({path,body});return modern('work');};
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-folder').children.filter(row=>row.value).length,1);
          assert.equal($('capabilities-folder').value,'work');assert.match(calls[0].path,/id=work$/);
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          assert.equal($('capabilities-folder').children.filter(row=>row.value).length,1);
          assert.ok(calls.every(row=>!row.path.includes('chat')&&!row.body));WorkspaceCapabilities.close();
        })()""")

    def test_busy_connection_is_reused_without_trust_changes_or_reconnect(self):
        self.run_case(r"""(async()=>{
          let timer;globalThis.setTimeout=fn=>{timer=fn;return 1;};globalThis.clearTimeout=()=>{timer=null;};
          const writes=[];api=async(path,body)=>{
            if(body)writes.push({path,body});
            if(path.startsWith('/api/session'))return {...active,trusted:false,state:'approval'};
            return modern('A',{state:'none',status:'awaiting-runtime'});
          };
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();timer();await flush();await flush();
          assert.deepEqual(writes,[]);assert.equal(active.state,'idle');WorkspaceCapabilities.close();
        })()""")

    def run_case(self, javascript, *, with_progress=False):
        harness = HARNESS
        if with_progress:
            harness = harness.replace(
                "const nodes=new Map();",
                "Element.prototype.getBoundingClientRect=function(){return {top:0,bottom:this.clientHeight};};"
                "const nodes=new Map();",
            )
            harness = harness.replace(
                "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
                "vm.runInContext(fs.readFileSync(process.argv[5],'utf8'),context,{filename:'progress-view.js'});"
                "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context,{filename:'app.js'});",
            )
        result = subprocess.run(
            [NODE, "-", str(ROOT / "local_app/web/app.js"), FIXTURE + javascript,
             str(ROOT / "local_app/web/capabilities.js"), str(ROOT / "local_app/web/progress-view.js")],
            input=harness, text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_task_elements_share_hidden_parent_outside_catalog_and_home_markup(self):
        class Structure(HTMLParser):
            void = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
                    'link', 'meta', 'param', 'source', 'track', 'wbr'}

            def __init__(self):
                super().__init__()
                self.stack, self.elements = [], {}

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if attrs.get('id'):
                    if attrs['id'] in self.elements:
                        raise AssertionError(f"Duplicate element id: {attrs['id']}")
                    self.elements[attrs['id']] = (attrs, tuple(self.stack))
                if tag not in self.void:
                    self.stack.append((tag, attrs.get('id')))

            def handle_startendtag(self, tag, attrs):
                self.handle_starttag(tag, attrs)
                if tag not in self.void:
                    self.handle_endtag(tag)

            def handle_endtag(self, tag):
                for index in range(len(self.stack) - 1, -1, -1):
                    if self.stack[index][0] == tag:
                        del self.stack[index:]
                        break

        structure = Structure()
        structure.feed((ROOT / 'local_app/web/index.html').read_text(encoding='utf-8'))
        attrs, ancestors = structure.elements['task-view']
        self.assertIn('hidden', attrs)
        self.assertIn('work-area', [identifier for _, identifier in ancestors])
        home_attrs = structure.elements['home-button'][0]
        self.assertNotIn('active', home_attrs.get('class', '').split())
        self.assertEqual(home_attrs.get('aria-current'), 'page')
        self.assertEqual(structure.elements['capabilities-open'][0].get('aria-current'), 'false')
        for identifier in ('branch-origin', 'imported-context', 'conversation',
                           'progress-view', 'requests', 'workspace-choice', 'verification-status'):
            with self.subTest(element=identifier):
                self.assertIn('task-view', [value for _, value in structure.elements[identifier][1]])
        for identifier in ('welcome', 'capabilities-view', 'composer', 'startup-health',
                           'upgrade-notice', 'error-banner'):
            with self.subTest(global_or_other_view=identifier):
                self.assertNotIn('task-view', [value for _, value in structure.elements[identifier][1]])

    def test_catalog_late_task_events_stay_hidden_and_return_keeps_latest_state_and_draft(self):
        self.run_case(r"""(async()=>{
          const taskIds=['branch-origin','imported-context','conversation','progress-view','requests','workspace-choice','verification-status'];
          const taskView=$('task-view');for(const id of taskIds)taskView.append($(id));
          const visible=node=>{for(let current=node;current;current=current.parent)if(current.hidden)return false;return true;};
          active={...active,state:'running',messages:[],verification:{state:'unverified',message:'earlier result'}};
          const original=active;pollController=new AbortController();const originalPoll=pollController;
          $('prompt').value='보내지 않은 초안';attachments=[{name:'draft.txt',path:'C:/fixture/draft.txt'}];
          const originalAttachments=attachments;
          WorkspaceProgressView.reset('A',{count:3,lastSeq:3,revision:1,available:true},'run-a');
          taskHeader();renderVerification();assert.equal(taskView.hidden,false);
          assert.equal($('home-button').attributes['aria-current'],'false');
          assert.equal(visible($('verification-status')),true);
          const calls=[];api=async(path,body)=>{calls.push({path,body});return modern('A');};
          WorkspaceCapabilities.open();await flush();
          assert.equal(taskView.hidden,true);assert.equal($('chat-title').textContent,'스킬과 기능');
          assert.equal($('home-button').attributes['aria-current'],'false');
          assert.equal($('capabilities-open').attributes['aria-current'],'page');
          const search=$('capabilities-search'),area=$('work-area');area.scrollTop=137;
          handleEvent({type:'verification',data:{state:'needs-review',message:'latest result'}});
          handleEvent({type:'choice',data:{id:'choice-a',schemaVersion:1,kind:'html-report-style',responseMode:'next-user-message',options:[{id:'minimalism',label:'미니멀리즘'}]}});
          handleEvent({type:'progress_changed',data:{progress:{count:7,lastSeq:7,revision:2,available:true}}});
          handleEvent({type:'status',data:{state:'running',label:'자료를 읽는 중'}});
          for(const id of taskIds)assert.equal(visible($(id)),false,id+' leaked into catalog');
          assert.equal(taskView.hidden,true);assert.equal(area.scrollTop,137);assert.equal(document.activeElement,search);
          assert.equal(active,original);assert.equal(active.state,'running');assert.equal(pollController,originalPoll);assert.equal(originalPoll.signal.aborted,false);
          assert.equal($('prompt').value,'보내지 않은 초안');assert.equal(attachments,originalAttachments);
          WorkspaceCapabilities.close();
          assert.equal(taskView.hidden,false);assert.equal($('chat-title').textContent,'업무 A');
          assert.equal($('home-button').attributes['aria-current'],'false');
          assert.equal($('capabilities-open').attributes['aria-current'],'false');
          assert.equal(visible($('verification-status')),true);assert.match(flatText($('verification-status')),/latest result/);
          assert.equal(visible($('workspace-choice')),true);assert.equal(active.choice.id,'choice-a');
          assert.match(flatText($('progress-view')),/7개 기록/);assert.equal($('prompt').value,'보내지 않은 초안');
          assert.equal(attachments,originalAttachments);assert.ok(calls.every(call=>call.body===undefined));
          showHome();assert.equal(taskView.hidden,true);assert.equal(active,null);
          assert.equal($('home-button').attributes['aria-current'],'page');
          assert.equal($('capabilities-open').attributes['aria-current'],'false');
          WorkspaceCapabilities.open();await flush();assert.equal($('home-button').attributes['aria-current'],'false');
          assert.equal($('capabilities-open').attributes['aria-current'],'page');
          WorkspaceCapabilities.close();assert.equal(taskView.hidden,true);
          assert.equal($('home-button').attributes['aria-current'],'page');
          assert.equal($('capabilities-open').attributes['aria-current'],'false');
        })()""", with_progress=True)

    def test_catalog_entry_aborts_expanded_progress_without_resetting_task_history(self):
        for request_scope in (False, True):
            with self.subTest(request_scope=request_scope):
                self.run_case(r"""(async()=>{
          active={...active,state:'running',messages:[],lastRunId:'run-a'};taskHeader();
          const requestScope=REQUEST_SCOPE,run=requestScope?'run-a':null;
          const progress=WorkspaceProgressView,host=requestScope?el('section'):$('progress-view');
          progress.reset('A',{count:5,lastSeq:5,revision:1,available:true},'run-a');
          // Request records have their own mounted reader; opening a run must
          // not silently redirect to the work-wide record panel.
          if(requestScope){$('conversation').append(host);assert.equal(progress.mountRequest(run,host),true);}
          let reply,signal;const paths=[];
          api=(path,body,currentSignal)=>{paths.push(path);return path.startsWith('/api/progress')?
            new Promise(resolve=>{reply=resolve;signal=currentSignal;}):Promise.resolve(modern('A'));};
          assert.equal(progress.open(run),true);assert.equal(host.querySelector('details').open,true);
          WorkspaceCapabilities.open();await flush();
          assert.equal(signal.aborted,true);assert.equal(host.querySelector('details').open,false);
          assert.equal(host.querySelector('.progress-body').children.length,0);
          $('work-area').scrollTop=91;
          reply({records:[{seq:1,runId:'run-a',kind:'report',text:'stale hidden detail'}],hasMore:false,nextBefore:null});await flush();
          assert.equal(host.querySelector('.progress-body').children.length,0);assert.equal($('work-area').scrollTop,91);
          progress.metadata({count:6,lastSeq:6,revision:2,available:true});
          assert.equal(progress.open(run),false);assert.equal(paths.filter(path=>path.startsWith('/api/progress')).length,1);
          WorkspaceCapabilities.close();
          assert.equal(progress.open(run),true);assert.equal(paths.filter(path=>path.startsWith('/api/progress')).length,2);
          assert.match(paths.at(-1),/id=A/);
          if(requestScope)assert.match(paths.at(-1),/runId=run-a/);else assert.doesNotMatch(paths.at(-1),/runId=/);
          progress.close();
        })()""".replace('REQUEST_SCOPE', 'true' if request_scope else 'false'), with_progress=True)

    def test_late_previous_workspace_reply_cannot_replace_current_catalog(self):
        self.run_case(r"""(async()=>{
          const pending=[];
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,body,signal,resolve}));
          WorkspaceCapabilities.open();
          active={...active,id:'B',title:'업무 B',workspace:'C:\\fixture\\B'};
          WorkspaceCapabilities.open();
          $('capabilities-folder').value='B';$('capabilities-folder').onchange();await flush();
          assert.equal(pending.length,2);assert.equal(pending[0].signal.aborted,true);
          pending[1].resolve(fixture('B'));await flush();
          assert.match(flatText($('capabilities-list')),/B-skill/);
          pending[0].resolve(fixture('A'));await flush();
          assert.match(flatText($('capabilities-list')),/B-skill/);
          assert.doesNotMatch(flatText($('capabilities-list')),/A-skill/);
          assert.match($('capabilities-context').textContent,/업무 B/);
          assert.equal($('capabilities-refresh').disabled,false);
        })()""")

    def test_close_aborts_pending_read_and_late_reply_does_not_reopen(self):
        self.run_case(r"""(async()=>{
          let reply,signal;
          api=(_,body,currentSignal)=>{signal=currentSignal;return new Promise(resolve=>reply=resolve);};
          WorkspaceCapabilities.open();WorkspaceCapabilities.close();
          assert.equal(signal.aborted,true);assert.equal(WorkspaceCapabilities.isOpen(),false);
          reply(fixture('A'));await flush();
          assert.equal($('capabilities-view').hidden,true);
          assert.equal(document.querySelector('.app').classList.contains('catalog-open'),false);
          assert.equal($('capabilities-list').children.length,0);
          assert.equal($('chat-title').textContent,'업무 A');
        })()""")

    def test_catalog_navigation_search_and_refresh_only_read_inventory(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          api=async(path,body)=>{calls.push({path,body});return fixture('A');};
          WorkspaceCapabilities.open();await flush();
          for(const type of ['tools','mcp','commands','skills'])$('capabilities-'+type+'-tab').onclick();
          $('capabilities-search').value='test:A';$('capabilities-search').oninput();
          await $('capabilities-refresh').onclick();
          WorkspaceCapabilities.close();
          assert.equal(calls.length,2);
          assert.ok(calls.every(call=>call.path==='/api/capabilities?scope=common&id=A'&&call.body===undefined));
          assert.equal(active.state,'idle');
        })()""")

    def test_keyboard_tabs_update_panel_accessible_label_and_roving_focus(self):
        self.run_case(r"""(async()=>{
          api=async()=>fixture('A');WorkspaceCapabilities.open();await flush();
          $('capabilities-tools-tab').onclick();
          assert.equal($('capabilities-panel').attributes['aria-labelledby'],'capabilities-tools-tab');
          assert.equal($('capabilities-tools-tab').attributes['aria-selected'],'true');
          assert.equal($('capabilities-skills-tab').tabIndex,-1);
          let prevented=false;
          $('capabilities-tools-tab').onkeydown({key:'End',preventDefault(){prevented=true;}});
          assert.equal(prevented,true);
          assert.equal($('capabilities-panel').attributes['aria-labelledby'],'capabilities-commands-tab');
          assert.equal($('capabilities-commands-tab').tabIndex,0);
          assert.equal($('capabilities-tools-tab').tabIndex,-1);
          assert.equal($('capabilities-summary').hidden,false);
          assert.match(flatText($('capabilities-summary')),/synthetic-model/);
        })()""")

    def test_omitted_list_is_unknown_while_reported_empty_list_is_zero(self):
        self.run_case(r"""(async()=>{
          api=async()=>fixture('A',{groups:{
            skills:{reported:false,items:[]},tools:{reported:true,items:[]}
          },installed:{state:'unavailable',skills:[]}});
          WorkspaceCapabilities.open();await flush();
          assert.match($('capabilities-empty').textContent,/전달받지 못/);
          assert.match($('capabilities-empty').textContent,/없다는 뜻은 아닙니다/);
          assert.equal($('capabilities-warning').hidden,true);
          assert.equal($('capabilities-overview').textContent,'목록 미확인');
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'CLI 미제공');
          $('capabilities-tools-tab').onclick();
          assert.match($('capabilities-empty').textContent,/목록이 비어/);
          assert.equal($('capabilities-warning').hidden,true);
          assert.equal($('capabilities-tools-tab').querySelector('[data-count]').textContent,'0');
        })()""")

    def test_installed_skill_count_excludes_collapsed_helpers_and_references_before_connection(self):
        self.run_case(r"""(async()=>{
          const skills=Array.from({length:48},(_,i)=>({name:'skill-'+i,description:'일반 설명',
            invocation:'company:skill-'+i,source:'company',userInvocable:true,kind:'skill'}));
          skills.push(...Array.from({length:3},(_,i)=>({name:'helper-'+i,description:'내부 설명',
            invocation:'codex:helper-'+i,source:'plugin',userInvocable:false,kind:'internal'})));
          skills.push({name:'knowledge',description:'참고 설명',invocation:'',kind:'reference',userInvocable:true});
          const groups=Object.fromEntries(['skills','tools','mcp','commands'].map(type=>[type,{reported:false,items:[]}]));
          api=async()=>fixture('A',{status:'awaiting-runtime',state:'unavailable',groups,
            installed:{state:'discovered',skills,limited:false}});
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'48');
          const groupsEl=$('capabilities-list').children;
          assert.equal(groupsEl.length,3);assert.equal(groupsEl[0].children[1].children.length,48);
          assert.equal(groupsEl[1].tagName,'DETAILS');assert.equal(groupsEl[1].open,false);
          assert.equal(groupsEl[2].tagName,'DETAILS');assert.equal(groupsEl[2].open,false);
          assert.match(flatText(groupsEl[1]),/내부 보조 스킬 · 3/);
          assert.match(flatText(groupsEl[2]),/참고 자료 · 1/);
          assert.equal(groupsEl[1].querySelector('code'),null);assert.equal(groupsEl[2].querySelector('code'),null);
          assert.match(flatText(groupsEl[1]),/출처: 플러그인 codex/);
          assert.equal($('capabilities-warning').hidden,true);
          for(const type of ['tools','mcp','commands']) {
            assert.equal($('capabilities-'+type+'-tab').querySelector('[data-count]').textContent,'연결 확인');
            $('capabilities-'+type+'-tab').onclick();
            assert.match($('capabilities-empty').textContent,/선택한 업무의 Claude 연결을 자동/);
          }
        })()""")

    def test_skill_count_merges_only_exact_invocations_and_keeps_namespace_owners(self):
        self.run_case(r"""(async()=>{
          api=async()=>fixture('A',{groups:{skills:{reported:true,items:[
            {name:'one:report',invocation:'/one:report',description:''},
            {name:'two:report',invocation:'/two:report',description:'둘'},
            {name:'report',invocation:'/report',description:'일반'},
            {name:'codex:helper',invocation:'/codex:helper',description:''}
          ]}},installed:{state:'discovered',skills:[
            {name:'report',invocation:'one:report',description:'설치 설명',source:'plugin',kind:'skill'},
            {name:'helper',invocation:'codex:helper',description:'내부 설명',source:'plugin',kind:'internal',userInvocable:false}
          ]}});
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'3');
          const main=$('capabilities-list').children[0],details=$('capabilities-list').children[1];
          assert.equal(main.children[1].children.length,3);assert.match(flatText(main),/설치 설명/);
          assert.match(flatText(main),/출처: 플러그인 one/);assert.match(flatText(main),/출처: 플러그인 two/);
          assert.match(flatText(main),/설치와 연결에서 확인/);assert.doesNotMatch(flatText(main),/helper/);
          assert.equal(details.querySelector('code'),null);assert.equal(details.open,false);
          $('capabilities-search').value='one:report';$('capabilities-search').oninput();
          assert.equal($('capabilities-list').children[0].children[1].children.length,1);
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'3');
          $('capabilities-search').value='codex';$('capabilities-search').oninput();
          assert.equal($('capabilities-list').children.length,1);
          assert.equal($('capabilities-list').children[0].open,true);
        })()""")

    def test_no_selection_and_reported_empty_have_distinct_readable_count_labels(self):
        self.run_case(r"""(async()=>{
          active=null;
          const groups=Object.fromEntries(['skills','tools','mcp','commands'].map(type=>[type,{reported:false,items:[]}]));
          api=async()=>fixture(null,{status:'no-session',state:'unavailable',groups,
            installed:{state:'not-selected',skills:[]}});
          WorkspaceCapabilities.open();await flush();
          for(const type of ['skills','tools','mcp','commands'])assert.equal($('capabilities-'+type+'-tab').querySelector('[data-count]').textContent,'연결 확인');
          assert.match($('capabilities-empty').textContent,/먼저 새 업무/);
          active={id:'A',title:'업무 A',workspace:'C:\\fixture\\A',state:'idle'};
          api=async()=>fixture('A',{groups:{skills:{reported:true,items:[]},tools:{reported:false,items:[]}},
            installed:{state:'discovered',skills:[]}});
          await $('capabilities-refresh').onclick();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'0');
          assert.equal($('capabilities-tools-tab').querySelector('[data-count]').textContent,'CLI 미제공');
          assert.equal($('capabilities-skills-tab').attributes['aria-label'],'스킬 · 0개');
        })()""")

    def test_unavailable_installed_inventory_keeps_its_specific_explanation(self):
        self.run_case(r"""(async()=>{
          for(const [state,notice] of [
            ['needs-trust','업무 폴더를 다시 확인하면 설치된 스킬을 조회할 수 있습니다.'],
            ['unavailable','이 폴더의 설치된 스킬 목록을 확인하지 못했습니다.'],
            ['demo','체험 모드에서는 실제 설치 정보와 설정을 읽지 않습니다.'],
            ['not-selected','업무를 선택하면 해당 폴더의 설치된 스킬을 확인할 수 있습니다.']
          ]) {
            api=async()=>fixture('A',{installed:{state,notice,skills:[]}});
            WorkspaceCapabilities.open();await flush();
            const text=$('capabilities-installed-note').textContent;
            assert.ok(text.includes(notice));assert.match(text,/목록만 조회/);
            assert.doesNotMatch(text,/설치 정보와 연결에서 확인한 스킬을 함께/);
            WorkspaceCapabilities.close();
          }
        })()""")

    def test_metadata_markup_remains_literal_text_and_never_creates_elements(self):
        self.run_case(r"""(async()=>{
          const dangerous='<img src=x onerror=alert(1)>',description='<script>bad()</script>';
          api=async()=>fixture('A',{groups:{skills:{reported:true,items:[{
            name:dangerous,description,invocation:'/literal:<svg onload=bad()>'
          }]}}});
          WorkspaceCapabilities.open();await flush();
          const list=$('capabilities-list');
          assert.match(flatText(list),/<img src=x onerror=alert\(1\)>/);
          assert.match(flatText(list),/<script>bad\(\)<\/script>/);
          assert.equal(list.querySelector('img'),null);assert.equal(list.querySelector('script'),null);
          assert.equal(list.querySelector('svg'),null);
        })()""")

    def test_open_close_preserves_current_task_draft_attachments_and_conversation(self):
        self.run_case(r"""(async()=>{
          $('prompt').value='아직 보내지 않은 요청';attachments=['C:\\fixture\\input.csv'];
          const draft={text:'저장된 초안',attachments:['draft.csv']};drafts.set('A',draft);
          const message=el('article','이전 답변','assistant');$('conversation').append(message);
          const selected=active;
          api=async()=>fixture('A');WorkspaceCapabilities.open();await flush();WorkspaceCapabilities.close();
          assert.equal(active,selected);assert.equal($('prompt').value,'아직 보내지 않은 요청');
          assert.equal(attachments[0],'C:\\fixture\\input.csv');assert.equal(drafts.get('A'),draft);
          assert.equal($('conversation').children[0],message);
          assert.equal($('chat-title').textContent,'업무 A');
        })()""")

    def test_stopped_connection_uses_historical_labels_without_authorization_claims(self):
        self.run_case(r"""(async()=>{
          api=async()=>fixture('A',{state:'last-seen',status:'last-seen'});
          WorkspaceCapabilities.open();await flush();$('capabilities-mcp-tab').onclick();
          const text=flatText($('capabilities-list'));
          assert.match(text,/마지막 연결/);assert.match(text,/마지막 상태: 연결됨/);
          assert.doesNotMatch(text,/승인됨|사용 가능|현재 연결에서 확인/);
          assert.match($('capabilities-installed-note').textContent,/권한이나 성공을 보장하지/);
        })()""")

    def test_common_is_independent_of_active_task_and_folder_query_captures_explicit_context(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          api=async(path,body)=>{calls.push({path,body});return modern(null,{status:'installed-only'});};
          WorkspaceCapabilities.open();await flush();
          assert.equal(calls[0].path,'/api/capabilities?scope=common&id=A');
          active={...active,id:'B',title:'업무 B',workspace:'C:\\fixture\\B'};
          sessions.push({...active});
          WorkspaceCapabilities.contextChanged(true);await flush();
          assert.equal(calls.length,1);
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          assert.equal(calls[1].path,'/api/capabilities?scope=folder&workspace=C%3A%5Cfixture%5CB&id=B');
          active={...active,id:'C',title:'업무 C',workspace:'C:\\fixture\\C'};
          WorkspaceCapabilities.contextChanged(true);await flush();
          await $('capabilities-refresh').onclick();
          assert.equal(calls[2].path,calls[1].path);
          assert.match($('capabilities-context').textContent,/업무 B/);
          assert.doesNotMatch($('capabilities-context').textContent,/업무 C/);
          assert.equal(active.id,'C');assert.ok(calls.every(call=>call.body===undefined));
        })()""")

    def test_common_shows_connection_counts_without_claiming_global_tools(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          api=async(path,body)=>{
            calls.push({path,body});const reply=modern('A');reply.context={scope:'common',workspace:null};
            reply.runtime.source={sessionId:'A',title:'업무 A',workspace:'C:\\fixture\\A'};
            reply.installed={state:'discovered',skills:[{name:'common-skill',invocation:'common',candidateId:'user:1',kind:'skill',source:'user',userInvocable:true}],
              diagnostics:{code:'metadata_read',summary:'정상 메타데이터'}};return reply;
          };
          WorkspaceCapabilities.open();await flush();
          assert.equal(calls[0].path,'/api/capabilities?scope=common&id=A');
          assert.equal($('capabilities-folder-label').textContent,'연결 기준 업무');assert.equal($('capabilities-folder').hidden,false);
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'1');
          for(const type of ['tools','mcp','commands']){
            $('capabilities-'+type+'-tab').onclick();
            assert.equal($('capabilities-'+type+'-tab').querySelector('[data-count]').textContent,'1');
            assert.match($('capabilities-context').textContent,/기준 업무: 업무 A/);
            assert.match(flatText($('capabilities-summary')),/폴더.*fixture.*A/);
          }
          assert.match($('capabilities-context').textContent,/공통 설치 스킬.*기준 업무: 업무 A/);
          assert.ok(calls.every(call=>call.body===undefined));assert.equal(active.id,'A');
        })()""")

    def test_common_connection_select_keeps_same_folder_sessions_distinct_and_rejects_old_reply(self):
        self.run_case(r"""(async()=>{
          const pending=[];sessions.push({id:'A2',title:'같은 폴더의 다른 연결',workspace:active.workspace},
            {id:'B',title:'다른 폴더 연결',workspace:'D:\\other'});
          $('prompt').value='보존할 질문';attachments=['keep.csv'];const original=active;
          selectSession=()=>{throw Error('must not select a task');};
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,body,signal,resolve}));
          WorkspaceCapabilities.open();const selector=$('capabilities-folder');
          assert.equal(selector.children.filter(row=>row.value).length,3);
          selector.value='A2';selector.onchange();await flush();assert.match(pending[1].path,/scope=common&id=A2$/);
          selector.value='B';selector.onchange();await flush();assert.match(pending[2].path,/scope=common&id=B$/);
          assert.equal(pending[0].signal.aborted,true);assert.equal(pending[1].signal.aborted,true);
          pending[2].resolve(modern('B'));await flush();pending[1].resolve(modern('A2'));pending[0].resolve(modern('A'));await flush();
          assert.match(flatText($('capabilities-list')),/B-skill/);assert.doesNotMatch(flatText($('capabilities-list')),/A-skill|A2-skill/);
          assert.match($('capabilities-context').textContent,/다른 폴더 연결/);
          assert.equal(active,original);assert.equal($('prompt').value,'보존할 질문');assert.equal(attachments[0],'keep.csv');
          assert.ok(pending.every(call=>call.body===undefined));
        })()""")

    def test_removed_common_connection_clears_pending_source_and_returns_to_current_task(self):
        self.run_case(r"""(async()=>{
          const pending=[];sessions.push({id:'B',title:'조회 연결',workspace:'D:\\other'});
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,signal,resolve}));
          WorkspaceCapabilities.open();$('capabilities-folder').value='B';$('capabilities-folder').onchange();await flush();
          sessions=sessions.filter(row=>row.id!=='B');WorkspaceCapabilities.contextChanged();await flush();
          assert.equal(pending.length,3);assert.match(pending[2].path,/id=A$/);assert.equal(pending[1].signal.aborted,true);
          pending[2].resolve(modern('A'));await flush();pending[1].resolve(modern('B'));await flush();
          assert.equal($('capabilities-folder').value,'A');assert.match(flatText($('capabilities-list')),/A-skill/);
          assert.doesNotMatch(flatText($('capabilities-list')),/B-skill/);
        })()""")

    def test_common_refreshes_selected_runtime_when_connection_reports_arrive(self):
        self.run_case(r"""(async()=>{
          const calls=[];let live=false,timer;
          api=async path=>{calls.push(path);return live?modern('A'):modern('A',{status:'awaiting-runtime',state:'unavailable',groups:{
            tools:{reported:false,items:[]},mcp:{reported:false,items:[]},commands:{reported:false,items:[]}}});};
          WorkspaceCapabilities.open();await flush();assert.equal($('capabilities-tools-tab').querySelector('[data-count]').textContent,'연결 확인');
          live=true;setTimeout=fn=>{timer=fn;return 1;};WorkspaceCapabilities.contextChanged(true);
          assert.equal(typeof timer,'function');await timer();await flush();
          assert.equal(calls.length,2);assert.ok(calls.every(path=>path==='/api/capabilities?scope=common&id=A'));
          for(const kind of ['tools','mcp','commands'])assert.equal($('capabilities-'+kind+'-tab').querySelector('[data-count]').textContent,'1');
        })()""")

    def test_scope_switch_ignores_late_reply_and_empty_folder_does_not_request_task(self):
        self.run_case(r"""(async()=>{
          const pending=[];active=null;sessions=[];
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,signal,resolve}));
          WorkspaceCapabilities.open();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();
          assert.equal(pending.length,1);assert.equal(pending[0].signal.aborted,true);
          pending[0].resolve(modern(null));await flush();
          assert.equal($('capabilities-list').children.length,0);
          assert.match($('capabilities-status').textContent,/새 업무/);
          assert.equal($('capabilities-folder').disabled,true);
          assert.equal($('capabilities-folder').value,'');
          assert.match($('capabilities-installed-note').textContent,/별도로 표시/);
          $('capabilities-scope-select').value='common';$('capabilities-scope-select').onchange();await flush();
          pending[1].resolve(modern(null));await flush();
          assert.equal(pending[1].path,'/api/capabilities?scope=common');
          assert.match($('capabilities-context').textContent,/공통/);
        })()""")

    def test_folder_dropdown_changes_only_catalog_and_preserves_choice_across_scope_and_close(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          api=async(path,body)=>{calls.push({path,body});return modern('A');};
          sessions.push({id:'B',title:'업무 B',workspace:'D:\\other\\B'});
          $('prompt').value='보존할 초안';attachments=['original.csv'];const selected=active;
          const draft={text:'저장된 초안',attachments:['draft.csv']};drafts.set('A',draft);
          const message=el('article','기존 대화');$('conversation').append(message);
          selectSession=()=>{throw Error('catalog must not switch tasks');};
          showDialog=()=>{throw Error('catalog must not open a dialog');};
          WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          const folder=$('capabilities-folder');
          const option=folder.children.find(item=>item.textContent.includes('D:\\other\\B'));
          assert.ok(option);folder.value=option.value;folder.onchange();await flush();
          const expected='/api/capabilities?scope=folder&workspace=D%3A%5Cother%5CB&id=B';
          assert.equal(calls.at(-1).path,expected);
          assert.equal(active,selected);assert.equal(active.trusted,true);
          assert.equal($('prompt').value,'보존할 초안');assert.equal(attachments[0],'original.csv');
          assert.equal(drafts.get('A'),draft);assert.equal($('conversation').children[0],message);
          $('capabilities-scope-select').value='common';$('capabilities-scope-select').onchange();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          assert.equal(calls.at(-1).path,expected);
          WorkspaceCapabilities.close();
          WorkspaceCapabilities.open();await flush();
          assert.equal(calls.at(-1).path,expected);
          assert.ok(calls.every(call=>call.path.startsWith('/api/capabilities?')&&call.body===undefined));
        })()""")

    def test_folder_dropdown_fast_switch_ignores_old_reply_and_reply_after_close(self):
        self.run_case(r"""(async()=>{
          const pending=[];
          sessions.push({id:'B',title:'업무 B',workspace:'C:\\fixture\\B'});
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,body,signal,resolve}));
          WorkspaceCapabilities.open();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          const folder=$('capabilities-folder'),option=folder.children.find(item=>item.textContent.includes('C:\\fixture\\B'));
          folder.value=option.value;folder.onchange();await flush();
          assert.equal(pending.length,3);assert.equal(pending[0].signal.aborted,true);assert.equal(pending[1].signal.aborted,true);
          pending[2].resolve(modern('B'));await flush();
          pending[1].resolve(modern('A'));pending[0].resolve(modern(null));await flush();
          assert.match(flatText($('capabilities-list')),/B-skill/);
          assert.doesNotMatch(flatText($('capabilities-list')),/A-skill/);
          assert.match($('capabilities-context').textContent,/업무 B/);
          $('capabilities-refresh').onclick();WorkspaceCapabilities.close();
          assert.equal(pending[3].signal.aborted,true);
          pending[3].resolve(modern('late'));await flush();
          assert.equal($('capabilities-view').hidden,true);assert.equal(WorkspaceCapabilities.isOpen(),false);
          assert.doesNotMatch(flatText($('capabilities-list')),/late-skill/);
        })()""")

    def test_folder_dropdown_deduplicates_windows_paths_and_keeps_explicit_runtime_source(self):
        self.run_case(r"""(async()=>{
          const calls=[];
          sessions.push({id:'A2',title:'같은 폴더 최신 업무',workspace:'c:/FIXTURE/a/',updated:30},
            {id:'B',title:'다른 업무',workspace:'D:\\another\\A',updated:20});
          api=async path=>{calls.push(path);return modern('A');};
          WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          const options=$('capabilities-folder').children.filter(item=>item.value);
          assert.equal(options.length,2);
          assert.ok(options.some(item=>item.textContent.includes('C:\\fixture\\A')));
          assert.ok(options.some(item=>item.textContent.includes('D:\\another\\A')));
          assert.match(calls.at(-1),/id=A$/);
          active={...sessions.find(item=>item.id==='A2')};
          const count=calls.length;WorkspaceCapabilities.contextChanged();await flush();
          await $('capabilities-refresh').onclick();
          assert.equal(calls.length,count+1);assert.match(calls.at(-1),/id=A$/);
          assert.match($('capabilities-context').textContent,/기준 업무: 업무 A/);
          sessions=sessions.filter(item=>item.id!=='A');
          WorkspaceCapabilities.contextChanged();await flush();
          assert.match(calls.at(-1),/id=A2$/);
          assert.match($('capabilities-context').textContent,/같은 폴더 최신 업무/);
        })()""")

    def test_folder_dropdown_without_active_task_defaults_to_newest_existing_directory(self):
        self.run_case(r"""(async()=>{
          active=null;
          sessions=[{id:'old',title:'이전 업무',workspace:'C:\\old',updated:1},
            {id:'new',title:'최근 업무',workspace:'C:\\new',created:9},
            {id:'new-older',title:'같은 폴더 이전 업무',workspace:'c:/NEW/',updated:3}];
          const calls=[];api=async path=>{calls.push(path);return modern('new');};
          WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          assert.match(calls.at(-1),/workspace=C%3A%5Cnew&id=new$/);
          assert.equal($('capabilities-folder').disabled,false);
          assert.equal($('capabilities-folder').children.filter(item=>item.value).length,2);
          assert.equal(active,null);
        })()""")

    def test_folder_dropdown_session_changes_update_options_and_clear_removed_selection(self):
        self.run_case(r"""(async()=>{
          const calls=[];api=async(path,body)=>{calls.push({path,body});return modern('A');};
          WorkspaceCapabilities.open();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          sessions.push({id:'B',title:'추가한 업무',workspace:'C:\\fixture\\B'});
          renderSessions();await flush();
          const folder=$('capabilities-folder'),option=folder.children.find(item=>item.textContent.includes('C:\\fixture\\B'));
          assert.ok(option);folder.value=option.value;folder.onchange();await flush();
          const beforeRename=calls.length;sessions.find(item=>item.id==='B').title='새 업무 이름';
          renderSessions();await flush();
          assert.equal(calls.length,beforeRename);assert.match($('capabilities-context').textContent,/새 업무 이름/);
          sessions=sessions.filter(item=>item.id!=='B');renderSessions();await flush();
          assert.equal(folder.value,'');assert.equal(calls.length,beforeRename);
          assert.equal($('capabilities-list').children.length,0);
          await $('capabilities-refresh').onclick();assert.equal(calls.length,beforeRename);
          $('capabilities-scope-select').value='common';$('capabilities-scope-select').onchange();await flush();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          assert.match(calls.at(-1).path,/id=A$/);
          assert.ok(calls.every(call=>call.path.startsWith('/api/capabilities?')&&call.body===undefined));
        })()""")

    def test_folder_dropdown_removed_selection_rejects_pending_result_and_unknown_option(self):
        self.run_case(r"""(async()=>{
          const pending=[];
          sessions.push({id:'B',title:'업무 B',workspace:'C:\\fixture\\B'});
          api=(path,body,signal)=>new Promise(resolve=>pending.push({path,signal,resolve}));
          WorkspaceCapabilities.open();
          $('capabilities-scope-select').value='folder';$('capabilities-scope-select').onchange();await flush();
          const folder=$('capabilities-folder'),option=folder.children.find(item=>item.textContent.includes('C:\\fixture\\B'));
          folder.value=option.value;folder.onchange();await flush();
          sessions=sessions.filter(item=>item.id!=='B');renderSessions();await flush();
          assert.equal(pending.length,3);assert.equal(pending[2].signal.aborted,true);assert.equal(folder.value,'');
          pending[2].resolve(modern('B'));await flush();
          assert.equal($('capabilities-list').children.length,0);
          folder.value='C:\\not-a-session';folder.onchange();await flush();
          assert.equal(pending.length,3);assert.equal(folder.value,'');
          WorkspaceCapabilities.close();pending[0].resolve(modern(null));pending[1].resolve(modern('A'));await flush();
        })()""")

    def test_candidate_identity_preserves_same_invocations_and_runtime_has_separate_count(self):
        self.run_case(r"""(async()=>{
          api=async()=>modern('A',{groups:{skills:{reported:true,items:[
            {name:'report',invocation:'/report'},
            {name:'report',invocation:'/report',candidateId:'project:bbb22222'}
          ]}},installed:{state:'discovered',skills:[
            {name:'report',invocation:'report',candidateId:'user:aaa11111',source:'user',userInvocable:true,kind:'skill'},
            {name:'report',invocation:'report',candidateId:'project:bbb22222',source:'project',userInvocable:true,kind:'skill'},
            {name:'helper',invocation:'helper',candidateId:'user:ccc33333',userInvocable:false,kind:'internal'}
          ]}});
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'2');
          const groups=$('capabilities-list').children;
          assert.equal(groups[0].children[1].children.length,2);
          assert.doesNotMatch(flatText(groups[0].children[1].children[0]),/설치와 연결에서 확인/);
          assert.match(flatText(groups[0].children[1].children[1]),/설치와 연결에서 확인/);
          assert.match(flatText(groups[0]),/aaa11111/);assert.match(flatText(groups[0]),/bbb22222/);
          assert.match(flatText(groups[2]),/연결 보고 목록 · 2/);assert.equal(groups[2].open,false);
          assert.match(flatText($('capabilities-summary')),/일반 설치 후보 2개/);
          assert.match(flatText($('capabilities-summary')),/연결 보고 2개/);
          $('capabilities-search').value='project';$('capabilities-search').oninput();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'2');
        })()""")

    def test_partial_zero_is_unknown_complete_zero_is_zero_and_context_is_disclosed(self):
        self.run_case(r"""(async()=>{
          const groups=Object.fromEntries(['skills','tools','mcp','commands'].map(type=>[type,{reported:false,items:[]}]))
          let installed={state:'partial',skills:[],limited:true,context:{configRootSource:'environment',actualCliContextVerified:false},
            diagnostics:{code:'ready',summary:'정상 등록을 확인했습니다.'}};
          api=async()=>modern(null,{status:'installed-only',state:'unavailable',groups,installed});
          WorkspaceCapabilities.open();await flush();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'미확인');
          assert.match($('capabilities-empty').textContent,/전체가 0개라는 뜻은 아닙니다/);
          assert.match($('capabilities-installed-note').textContent,/앱 환경에서 지정된 설정 기준/);
          assert.match($('capabilities-installed-note').textContent,/설정 일치는 미확인/);
          assert.doesNotMatch($('capabilities-warning').textContent,/정상 등록/);
          installed={...installed,state:'discovered',limited:false};await $('capabilities-refresh').onclick();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'0');
          assert.equal($('capabilities-warning').hidden,true);
          assert.match($('capabilities-empty').textContent,/일반 스킬이 없어요/);
          installed={...installed,state:'unavailable'};await $('capabilities-refresh').onclick();
          assert.equal($('capabilities-skills-tab').querySelector('[data-count]').textContent,'미확인');
          assert.doesNotMatch(flatText($('capabilities-summary')),/연결 보고 수를 표시합니다/);
        })()""")

    def test_tool_groups_use_provenance_and_preserve_unknown_original_names(self):
        self.run_case(r"""(async()=>{
          api=async()=>modern('A',{groups:{tools:{reported:true,items:[
            {name:'Read',displayName:'파일 읽기',kind:'builtin',description:'파일 내용을 읽습니다.',descriptionSource:'reference',classificationSource:'reference'},
            {name:'DesignSync',kind:'unknown',description:'',descriptionSource:'unknown',classificationSource:'unknown'},
            {name:'CompanyTool',kind:'harness',description:'실제 설명',descriptionSource:'runtime',classificationSource:'runtime'},
            {name:'mcp__research__lookup',kind:'mcp',server:'research',descriptionSource:'unknown',classificationSource:'qualified-name'}
          ]}}});
          WorkspaceCapabilities.open();await flush();$('capabilities-tools-tab').onclick();
          assert.equal($('capabilities-tools-tab').querySelector('[data-count]').textContent,'4');
          const groups=$('capabilities-list').children;
          assert.equal(groups.length,4);assert.match(flatText(groups[0]),/설명: 연결에서 제공/);
          assert.match(flatText(groups[2]),/DesignSync/);assert.match(flatText(groups[2]),/종류 미확인/);
          assert.equal(groups[3].tagName,'DETAILS');assert.equal(groups[3].open,false);
          assert.match(flatText(groups[3]),/파일 읽기/);assert.match(flatText(groups[3]),/Read/);
          assert.match(flatText(groups[3]),/공식 도구명 대조/);
          $('capabilities-search').value='Read';$('capabilities-search').oninput();
          assert.equal($('capabilities-list').children.length,1);assert.equal($('capabilities-list').children[0].open,true);
        })()""")


if __name__ == "__main__":
    unittest.main()
