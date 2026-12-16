"""Focused checks for default-on and manual input compatibility settings, without GUI input."""
from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
SCRIPT = ROOT / "local_app/web/input-compatibility.js"
HARNESS = r'''
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const observers=[],windowListeners=new Map();
class Element {
  constructor(id){this.id=id;this.textContent='';this.hidden=false;this.open=false;this.dataset={};this.attributes=new Map();this.listeners=new Map();}
  setAttribute(key,value){this.attributes.set(key,String(value));}
  getAttribute(key){return this.attributes.get(key)??null;}
  addEventListener(kind,handler){if(!this.listeners.has(kind))this.listeners.set(kind,new Set());this.listeners.get(kind).add(handler);}
  removeEventListener(kind,handler){this.listeners.get(kind)?.delete(handler);}
  dispatch(kind){for(const handler of this.listeners.get(kind)||[])handler({type:kind,target:this});}
  click(){this.dispatch('click');}
  focus(){document.activeElement=this;}
  showModal(){this.open=true;for(const observer of observers)if(observer.target===this)observer.callback();}
  close(){this.open=false;this.dispatch('close');for(const observer of observers)if(observer.target===this)observer.callback();}
}
global.MutationObserver=class {
  constructor(callback){this.callback=callback;observers.push(this);}
  observe(target,options){this.target=target;this.options=options;}
  disconnect(){this.target=null;}
};
const names=['section','auto','toggle','save','restore','refresh','current','saved','next','reason','restart','message'];
const elements=new Map(names.map(name=>['input-compatibility-'+name,new Element('input-compatibility-'+name)]));
elements.set('settings-dialog',new Element('settings-dialog'));
global.document={getElementById:id=>elements.get(id)||null,activeElement:null};
global.addEventListener=(kind,handler)=>{if(!windowListeners.has(kind))windowListeners.set(kind,new Set());windowListeners.get(kind).add(handler);};
global.removeEventListener=(kind,handler)=>windowListeners.get(kind)?.delete(handler);
const $=name=>elements.get('input-compatibility-'+name),dialog=elements.get('settings-dialog');
const base={mode:'off',enabled:false,requested:false,applied:false,restartRequired:false,available:true,canEnable:true,override:null,reason:null,automatic:false,requestedKnown:true};
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const settle=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
const calls=[];let closed=false;
const mount=handler=>WorkspaceInputCompatibility.mount({api:async(path,data)=>{calls.push({path,data});return handler(path,data);},isClosed:()=>closed});
const open=async()=>{dialog.showModal();await settle();};
const disabled=name=>$(name).getAttribute('aria-disabled')==='true';
vm.runInThisContext(fs.readFileSync(process.argv[2],'utf8'),{filename:process.argv[2]});
'''


@unittest.skipUnless(NODE, "Node.js is required")
class InputCompatibilityFrontendTests(unittest.TestCase):
    def run_case(self, source):
        result = subprocess.run(
            [NODE, "-", str(SCRIPT)],
            input=HARNESS + "\n(async()=>{\n" + source + "\n})().catch(error=>{console.error(error);process.exitCode=1;});",
            text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_reads_only_when_settings_open_and_mount_is_idempotent(self):
        self.run_case(r'''
          assert.equal(mount(()=>base),true);assert.equal(calls.length,0);
          assert.equal(mount(()=>base),false);assert.equal(observers.length,1);
          assert.deepEqual(observers[0].options,{attributes:true,attributeFilter:['open']});
          await open();assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
          assert.equal(calls[0].path,'/api/input-compatibility');
          dialog.close();await open();assert.equal(calls.length,2);
        ''')

    def test_saved_current_and_next_are_distinct_and_only_explicit_save_posts(self):
        self.run_case(r'''
          mount((path,data)=>data?{...base,mode:'on',enabled:true,requested:true,restartRequired:true}:base);
          await open();$('toggle').click();
          assert.equal($('toggle').getAttribute('aria-pressed'),'true');
          assert.equal($('saved').textContent,'사용 안 함');assert.equal($('current').textContent,'기존 방식');
          assert.equal($('next').textContent,'기존 방식');assert.equal(calls.length,1);
          await WorkspaceInputCompatibility.save();
          assert.deepEqual(calls[1],{path:'/api/input-compatibility',data:{mode:'on'}});
          assert.equal($('saved').textContent,'항상 사용');assert.equal($('current').textContent,'기존 방식');
          assert.equal($('next').textContent,'호환 방식');assert.equal($('restart').hidden,false);
          assert.equal($('message').textContent,'선택을 저장했어요.');
          assert.equal(disabled('save'),true);
        ''')

    def test_unconfirmed_host_cannot_enable_even_through_public_save(self):
        self.run_case(r'''
          mount(()=>({...base,canEnable:false,reason:'현재 입력 상태를 확인하지 못했어요.'}));await open();
          assert.equal(disabled('toggle'),true);$('toggle').click();
          await WorkspaceInputCompatibility.save(true);$('save').click();await settle();
          assert.equal(calls.length,1);assert.equal($('toggle').getAttribute('aria-pressed'),'false');
          assert.match($('reason').textContent,/입력 상태를 확인하지 못/);
        ''')

    def test_default_on_can_be_explicitly_disabled_then_reenabled(self):
        self.run_case(r'''
          let selected=true,automatic=true;
          mount((path,data)=>{if(data){selected=data.mode!=='off';automatic=data.mode==='auto';}
            return {...base,mode:automatic?'auto':selected?'on':'off',enabled:selected,requested:selected,applied:true,restartRequired:!selected,automatic};});
          await open();assert.equal(calls.length,1);assert.equal(calls[0].data,undefined);
          assert.equal($('saved').textContent,'자동');assert.equal($('current').textContent,'호환 방식');
          assert.equal($('auto').getAttribute('aria-pressed'),'true');assert.equal($('toggle').getAttribute('aria-pressed'),'false');
          assert.equal($('next').textContent,'호환 방식');assert.equal(disabled('restore'),false);
          $('restore').click();$('save').click();await settle();assert.deepEqual(calls[1].data,{mode:'off'});
          assert.equal($('saved').textContent,'사용 안 함');assert.equal($('current').textContent,'호환 방식');
          assert.equal($('next').textContent,'기존 방식');assert.equal($('restart').hidden,false);
          $('toggle').click();await WorkspaceInputCompatibility.save();assert.deepEqual(calls[2].data,{mode:'on'});
          assert.equal($('saved').textContent,'항상 사용');assert.equal($('next').textContent,'호환 방식');
          assert.equal($('current').textContent,'호환 방식');assert.equal($('restart').hidden,true);
        ''')

    def test_default_on_before_host_ready_allows_opt_out_without_guessing_applied_route(self):
        self.run_case(r'''
          mount((path,data)=>({...base,applied:null,available:false,canEnable:false,
            mode:data?'off':'auto',enabled:!data,requested:!data,automatic:!data,requestedKnown:true}));
          await open();assert.equal($('saved').textContent,'자동');
          assert.equal($('current').textContent,'확인하지 못함');assert.equal($('next').textContent,'호환 방식');
          assert.equal($('auto').getAttribute('aria-pressed'),'true');assert.equal(disabled('restore'),false);
          $('restore').click();$('save').click();await settle();assert.deepEqual(calls[1].data,{mode:'off'});
          assert.equal($('saved').textContent,'사용 안 함');assert.equal($('next').textContent,'기존 방식');
          assert.equal($('current').textContent,'확인하지 못함');assert.equal(disabled('save'),true);
          assert.equal(disabled('toggle'),true);
        ''')

    def test_legacy_off_requires_a_real_choice_to_pin_then_can_restore_auto(self):
        self.run_case(r'''
          let mode='legacy-off';
          mount((path,data)=>{
            if(data)mode=data.mode;
            const enabled=mode==='auto'||mode==='on';
            return {...base,mode,automatic:mode==='auto',enabled,requested:enabled,restartRequired:enabled};
          });
          await open();assert.equal($('saved').textContent,'이전 설정(끔)');
          assert.match($('reason').textContent,/입력 복구에 성공/);
          assert.equal(disabled('save'),true);await WorkspaceInputCompatibility.save('legacy-off');
          assert.equal(calls.length,1);$('restore').click();assert.equal(calls.length,1);
          assert.equal(disabled('save'),false);$('save').click();await settle();
          assert.equal(mode,'off');assert.equal($('saved').textContent,'사용 안 함');
          assert.equal($('reason').hidden,true);assert.equal($('restart').hidden,true);
          $('auto').click();assert.equal($('auto').getAttribute('aria-pressed'),'true');
          assert.equal($('restore').getAttribute('aria-pressed'),'false');
          await WorkspaceInputCompatibility.save();assert.equal(mode,'auto');
          assert.equal($('saved').textContent,'자동');assert.equal($('restart').hidden,false);
          $('toggle').click();assert.equal(disabled('save'),false);
          await WorkspaceInputCompatibility.save();assert.equal(mode,'on');
          assert.equal($('saved').textContent,'항상 사용');assert.equal($('next').textContent,'호환 방식');
          assert.deepEqual(calls.slice(1).map(c=>c.data),[{mode:'off'},{mode:'auto'},{mode:'on'}]);
        ''')

    def test_auto_cannot_override_test_environment_or_an_unverified_host(self):
        self.run_case(r'''
          let state={...base,mode:'legacy-off',canEnable:false};
          mount(()=>state);await open();assert.equal(disabled('auto'),true);
          $('auto').click();await WorkspaceInputCompatibility.save('auto');assert.equal(calls.length,1);
          state={...base,mode:'legacy-off',override:true,requested:true,applied:true,canEnable:false};
          await WorkspaceInputCompatibility.refresh();assert.equal(disabled('auto'),true);
          assert.equal($('saved').textContent,'이전 설정(끔)');assert.equal($('current').textContent,'호환 방식');
          await WorkspaceInputCompatibility.save('auto');assert.equal(calls.length,2);
        ''')

    def test_save_must_return_an_explicit_choice_not_an_automatic_inference(self):
        self.run_case(r'''
          mount(()=>({...base,mode:'auto',enabled:true,requested:true,automatic:true,requestedKnown:true}));await open();
          await WorkspaceInputCompatibility.save(false);
          assert.match($('message').textContent,/저장을 확인하지 못했어요/);
          assert.equal($('saved').textContent,'확인하지 못함');
        ''')

    def test_save_cannot_infer_opt_out_from_missing_policy_acknowledgment(self):
        self.run_case(r'''
          let savedResponse={...base};delete savedResponse.automatic;
          mount((path,data)=>data?savedResponse:{...base,mode:'auto',enabled:true,requested:true,automatic:true});await open();
          await WorkspaceInputCompatibility.save(false);
          assert.match($('message').textContent,/저장을 확인하지 못했어요/);
          savedResponse={...base};delete savedResponse.requestedKnown;
          await WorkspaceInputCompatibility.refresh();await WorkspaceInputCompatibility.save(false);
          assert.match($('message').textContent,/저장을 확인하지 못했어요/);
          savedResponse={...base,requestedKnown:false};
          await WorkspaceInputCompatibility.refresh();await WorkspaceInputCompatibility.save(false);
          assert.match($('message').textContent,/저장을 확인하지 못했어요/);
        ''')

    def test_restore_is_allowed_when_current_environment_is_unavailable(self):
        self.run_case(r'''
          mount((path,data)=>({...base,available:false,canEnable:false,applied:null,mode:data?'off':'on',enabled:!data,requested:!data}));
          await open();assert.equal(disabled('restore'),false);$('restore').click();$('save').click();await settle();
          assert.deepEqual(calls[1].data,{mode:'off'});assert.equal($('saved').textContent,'사용 안 함');
          assert.equal($('current').textContent,'확인하지 못함');assert.equal(disabled('toggle'),true);
        ''')

    def test_both_override_values_block_enabling_but_saved_true_can_be_disabled(self):
        self.run_case(r'''
          let override=false,enabled=false;
          mount((path,data)=>{if(data)enabled=data.mode!=='off';return {...base,mode:enabled?'on':'off',override,enabled,requested:override,applied:override};});
          await open();$('toggle').click();await WorkspaceInputCompatibility.save(true);assert.equal(calls.length,1);
          assert.match($('reason').textContent,/시험용 실행 설정.*일반 앱/);
          override=true;await WorkspaceInputCompatibility.refresh();assert.equal(disabled('toggle'),true);
          enabled=true;await WorkspaceInputCompatibility.refresh();$('restore').click();$('save').click();await settle();
          assert.deepEqual(calls.at(-1).data,{mode:'off'});assert.equal($('saved').textContent,'사용 안 함');
          assert.equal($('current').textContent,'호환 방식');assert.equal($('next').textContent,'호환 방식');
          assert.match($('message').textContent,/시험용 실행 설정이 우선/);
        ''')

    def test_pending_save_has_one_post_and_keeps_focused_control(self):
        self.run_case(r'''
          const pending=deferred();mount((path,data)=>data?pending.promise:base);await open();
          $('toggle').click();$('save').focus();$('save').click();$('save').click();$('restore').click();$('toggle').click();
          await WorkspaceInputCompatibility.save(true);await WorkspaceInputCompatibility.refresh();
          assert.equal(calls.length,2);assert.equal(document.activeElement,$('save'));
          assert.equal($('toggle').getAttribute('aria-pressed'),'true');assert.equal(disabled('save'),true);
          assert.equal($('section').getAttribute('aria-busy'),'true');
          pending.resolve({...base,mode:'on',enabled:true,requested:true,restartRequired:true});await settle();
          assert.equal(document.activeElement,$('save'));assert.equal($('section').getAttribute('aria-busy'),'false');
        ''')

    def test_http_failure_never_reports_saved_and_requires_fresh_read(self):
        self.run_case(r'''
          mount((path,data)=>{if(data)throw Error('HTTP 400');return base;});await open();$('toggle').click();
          await WorkspaceInputCompatibility.save();assert.match($('message').textContent,/저장을 확인하지 못했어요/);
          assert.doesNotMatch($('message').textContent,/저장했어요/);assert.equal($('saved').textContent,'확인하지 못함');
          assert.equal(disabled('save'),true);assert.equal(disabled('refresh'),false);
          $('refresh').click();await settle();assert.equal($('saved').textContent,'사용 안 함');
          assert.equal($('toggle').getAttribute('aria-pressed'),'false');
        ''')

    def test_get_failure_can_retry_without_background_requests(self):
        self.run_case(r'''
          let fail=true;mount(()=>{if(fail)throw Error('offline');return base;});await open();
          assert.equal(disabled('toggle'),true);assert.equal(disabled('refresh'),false);
          assert.match($('message').textContent,/확인하지 못했어요/);assert.equal(calls.length,1);
          fail=false;$('refresh').click();await settle();assert.equal(calls.length,2);assert.equal(disabled('toggle'),false);
        ''')

    def test_strict_response_validation_and_configuration_warning(self):
        self.run_case(r'''
          let response=base;mount(()=>response);await open();
          for(const key of ['mode','enabled','requested','restartRequired','available','canEnable','applied','override','automatic','requestedKnown']){
            response={...base,[key]:1};await WorkspaceInputCompatibility.refresh();
            assert.equal(disabled('toggle'),true,key);assert.equal($('saved').textContent,'확인하지 못함',key);
          }
          for(const responseValue of [null,[],{...base,mode:'auto'},{...base,mode:null},{...base,mode:'on'},{...base,reason:4},{...base,warning:{}},{...base,applied:undefined}]){
            response=responseValue;await WorkspaceInputCompatibility.refresh();assert.equal(disabled('save'),true);
          }
          response={...base,mode:null,warning:'저장한 설정을 읽지 못해 기본값으로 표시해요.'};
          await WorkspaceInputCompatibility.refresh();assert.match($('reason').textContent,/기본값으로 표시/);
        ''')

    def test_success_response_must_match_requested_saved_value(self):
        self.run_case(r'''
          mount(()=>base);await open();$('toggle').click();await WorkspaceInputCompatibility.save();
          assert.match($('message').textContent,/저장을 확인하지 못했어요/);assert.equal(disabled('save'),true);
        ''')

    def test_stale_read_from_previous_open_does_not_replace_new_snapshot(self):
        self.run_case(r'''
          const first=deferred();let count=0;mount(()=>++count===1?first.promise:base);
          dialog.showModal();dialog.close();await open();
          assert.equal(calls.length,2);assert.equal($('saved').textContent,'사용 안 함');
          first.resolve({...base,mode:'on',enabled:true,requested:true});await settle();
          assert.equal($('saved').textContent,'사용 안 함');assert.equal($('toggle').getAttribute('aria-pressed'),'false');
        ''')

    def test_close_reopen_during_save_waits_then_reads_actual_state(self):
        self.run_case(r'''
          const write=deferred();let stored=false;
          mount((path,data)=>data?write.promise:{...base,mode:stored?'on':'off',enabled:stored,requested:stored,restartRequired:stored});
          await open();$('toggle').click();$('save').click();dialog.close();await open();
          $('save').click();assert.equal(calls.length,2);stored=true;
          write.resolve({...base,mode:'on',enabled:true,requested:true,restartRequired:true});await settle();
          assert.equal(calls.length,3);assert.equal(calls[2].data,undefined);assert.equal($('saved').textContent,'항상 사용');
          assert.equal($('message').textContent,'');
        ''')

    def test_closed_app_blocks_writes_and_dispose_removes_listeners(self):
        self.run_case(r'''
          mount(()=>base);await open();$('toggle').click();closed=true;
          $('save').click();$('restore').click();await WorkspaceInputCompatibility.save(true);
          assert.equal(calls.length,1);closed=false;WorkspaceInputCompatibility.dispose();
          assert.equal(observers[0].target,null);assert.equal(windowListeners.get('pagehide').size,0);
          $('toggle').click();$('save').click();dialog.close();await open();assert.equal(calls.length,1);
        ''')

    def test_pagehide_prevents_pending_response_from_mutating_controls(self):
        self.run_case(r'''
          const pending=deferred();mount(()=>pending.promise);dialog.showModal();
          for(const handler of [...windowListeners.get('pagehide')])handler();
          const previous=$('saved').textContent;pending.resolve({...base,mode:'on',enabled:true,requested:true});await settle();
          assert.equal($('saved').textContent,previous);assert.equal(observers[0].target,null);
        ''')


class InputCompatibilityMarkupTests(unittest.TestCase):
    def test_controls_are_native_buttons_and_accessible_without_custom_key_handlers(self):
        class Parser(HTMLParser):
            def __init__(self):
                super().__init__();self.elements={};self.scripts=[];self.styles=[]
            def handle_starttag(self, tag, attrs):
                values=dict(attrs)
                if "id" in values:self.elements[values["id"]]=(tag,values)
                if tag=="script":self.scripts.append(values.get("src"))
                if tag=="link":self.styles.append(values.get("href"))
        parser=Parser();parser.feed((ROOT/"local_app/web/index.html").read_text(encoding="utf-8"))
        for suffix in ["auto","toggle","save","restore","refresh"]:
            tag,attrs=parser.elements["input-compatibility-"+suffix]
            self.assertEqual((tag,attrs["type"]),("button","button"))
        for suffix in ["auto","toggle","restore"]:
            self.assertEqual(parser.elements["input-compatibility-"+suffix][1]["aria-pressed"],"false")
        attrs=parser.elements["input-compatibility-choice"][1]
        self.assertEqual(attrs["role"],"group")
        for identity in (attrs["aria-labelledby"]+" "+attrs["aria-describedby"]).split():
            self.assertIn(identity,parser.elements)
        self.assertEqual(parser.elements["input-compatibility-message"][1]["role"],"status")
        self.assertGreater(parser.scripts.index("/input-compatibility.js"),parser.scripts.index("/app.js"))
        self.assertIn("/input-compatibility.css",parser.styles)
        script=SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('addEventListener("keydown"',script)
        self.assertNotIn('addEventListener("keyup"',script)


if __name__=="__main__":
    unittest.main()
