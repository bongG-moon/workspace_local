"""Exercise the real recovery bridge and its app.js hooks without a GUI or user files."""
from pathlib import Path
import shutil
import subprocess
import unittest


WEB = Path(__file__).resolve().parents[1] / "local_app/web"
NODE = shutil.which("node")
HARNESS = r'''
const assert=require("node:assert/strict"), fs=require("node:fs"), vm=require("node:vm");
const {webcrypto,createHash}=require("node:crypto");
const read=name=>fs.readFileSync(process.argv[2]+"/"+name,"utf8");
const app=read("app.js"), start=app.indexOf("globalThis.WorkspaceInputRecovery?.attach({");
const end=app.indexOf("globalThis.WorkspaceStartupHealth?.attach({",start);
assert.ok(start>=0 && end>start,"recovery hooks missing");
const bridge=new vm.Script(read("input-recovery.js"),{filename:"input-recovery.js"});
const wire=new vm.Script(app.slice(start,end),{filename:"app.js recovery hooks"});
const deferred=()=>{let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {promise,resolve,reject};};
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function page(){
  const calls=[], notices=[], listeners={}, saves=[], drafts=new Map(), stashes=[], dialogs=[];
  const timers=new Map();
  const later=(fn,delay=0)=>{const timer={unref(){return this;}};timers.set(timer,{fn,due:ctx.now+delay});return timer;};
  const advance=ms=>{
    ctx.now+=ms;
    for(const [timer,{fn,due}] of timers)if(due<=ctx.now){timers.delete(timer);fn();}
  };
  const folder={open:false};
  const elements={"folder-dialog":folder,"folder-form":{dataset:{resume:"no"}},"task-name":{value:""},
    trust:{checked:false},"folder-mode-new":{checked:true},"confirm-folder":{disabled:false},
    "choose-managed":{disabled:false},"browse-folder":{disabled:false}};
  const status={bootstrap:true,pageReady:true,missing:[]};
  const store={isReady:()=>true,hasPending:()=>false,flush:async()=>{saves.push("flush");},
    keepForRecovery:id=>id!=="archived",isArchived:id=>id==="archived"};
  const listen=(kind,fn)=>{(listeners[kind]??=[]).push(fn);};
  const emit=(type,props={})=>{
    const event={type,isTrusted:true,defaultPrevented:false,...props,
      get key(){throw Error("no keystroke access");},get clientX(){throw Error("no coordinate access");}};
    for(const fn of listeners[type]||[])fn(event);
    return event;
  };
  const ctx=vm.createContext({
    TextEncoder,Uint8Array,queueMicrotask,setTimeout:later,clearTimeout:timer=>timers.delete(timer),
    crypto:{subtle:{digest:(...args)=>webcrypto.subtle.digest(...args)}},
    Date:{now:()=>ctx.now},now:1,focused:true,addEventListener:listen,
    document:{addEventListener:listen,visibilityState:"visible",hasFocus:()=>ctx.focused,
      getElementById:id=>elements[id],querySelectorAll:selector=>{
        assert.equal(selector,"dialog[open]");return folder.open?[folder,...dialogs]:dialogs;
      }},
    $:id=>elements[id], boot:{window:{mode:"desktop"}}, api:async(...args)=>calls.push(JSON.stringify(args)),
    WorkspaceDraftPersistence:store, WorkspaceStartupHealth:{snapshot:()=>status},
    WorkspaceUpgrade:{isLocked:()=>false},WorkspaceShortcuts:{exportStashes:()=>stashes},
    WorkspaceAttachments:{isUploading:()=>false},WorkspaceWorkflow:{isSubmitting:()=>false},
    WorkspaceSessionGroups:{isSaving:()=>false,isDragging:()=>false},
    pendingSelection:false, chatCreation:false, hasTaskOperations:()=>false, restartingConnections:new Set(),
    appClosed:false, quitting:false,sending:false,choiceSubmission:false,modelChanging:false,permissionChanging:false,
    effortChanging:false,connectionPreparing:false,connectionRestarting:()=>false,attachmentPicking:false,
    pendingConfirmation:false,managedRootChoice:null,sessionPointerDrag:null,sessionOrderSaving:false,
    hidingSessionIds:new Set(),currentMode:"work",active:{id:"A"},text:"초안",attachments:["파일"],drafts,
    saveDraft:()=>saves.push("draft"),persistMode:()=>saves.push("mode"),composerText:()=>ctx.text,
    toast:message=>notices.push(message)
  });
  bridge.runInContext(ctx);
  wire.runInContext(ctx);
  const rec=ctx.WorkspaceInputRecovery;
  async function proof(save=false){
    assert.equal(rec.begin(save),true);
    for(let i=0;i<300&&rec.proof()==="pending";i++)await new Promise(resolve=>setTimeout(resolve,1));
    const value=rec.proof();
    assert.notEqual(value,"pending");return value;
  }
  return {ctx,rec,proof,emit,calls,notices,saves,store,status,folder,elements,dialogs,drafts,stashes,timers,advance};
}
'''


@unittest.skipUnless(NODE, "Node.js is required")
class InputRecoveryFrontendTests(unittest.TestCase):
    def run_case(self, source):
        result = subprocess.run(
            [NODE, "-", str(WEB)],
            input=HARNESS + "\n(async()=>{\n" + source + "\n})().catch(error=>{console.error(error);process.exitCode=1;});",
            text=True, encoding="utf-8", capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_script_load_order_and_failed_watch_request_leave_ui_usable(self):
        self.run_case(r'''
new vm.Script(app,{filename:"app.js"});
const scripts=[...read("index.html").matchAll(/<script\b[^>]*\bsrc="\/([^"]+)"[^>]*>/g)].map(m=>m[1]);
assert.ok(scripts.includes("input-recovery.js"));
assert.ok(scripts.indexOf("input-recovery.js")<scripts.indexOf("app.js"));
const p=page();
p.folder.open=true;
p.ctx.api=async()=>{throw Error("unavailable");};
p.rec.watch();await settle();
assert.equal(p.rec.available(),true);
assert.deepEqual(p.saves,[]);assert.deepEqual(p.notices,[]);
''')

    def test_interactive_init_waits_for_deferred_shortcuts_before_restoring_stashes(self):
        self.run_case(r'''
const init=app.slice(app.indexOf("async function init(){"),app.lastIndexOf("document.querySelectorAll("));
const attach=app.slice(app.indexOf("globalThis.WorkspaceDraftPersistence?.attach("),
  app.indexOf("globalThis.WorkspaceRecovery?.mount("));
const noOp=()=>{};
for(const mode of ["deferred","loaded","missing"]){
  const {ctx,emit,elements,rec,stashes}=page(),steps=[];
  ctx.document.readyState=mode==="missing"?"complete":"interactive";
  elements["demo-banner"]={};
  vm.runInContext(read("drafts.js"),ctx);
  Object.assign(ctx,{
    drafts:ctx.WorkspaceDraftPersistence.createMap(),text:"",attachments:[],selectionGeneration:0,
    bootstrapShutdownState:noOp,updateModeNavigation:noOp,renderConnection:noOp,renderSessions:noOp,
    taskHeader:noOp,setPanel:noOp,setStatus:noOp,loadExtensions:noOp,sessions:[],
    api:async path=>{
      steps.push(path);
      if(path==="/api/bootstrap")return {sessions:[]};
      assert.equal(path,"/api/drafts");
      return {selectedId:"A",entries:[{id:"B",revision:1,draft:null,
        stash:{text:"임시 보관",attachments:[],selectionStart:0,selectionEnd:2}}]};
    }
  });
  ctx.WorkspaceStartupHealth.bootstrapReady=()=>steps.push("ready");
  ctx.WorkspaceUpgrade.bootstrap=noOp;
  const shortcuts=ctx.WorkspaceShortcuts;
  shortcuts.restoreStashes=rows=>{steps.push("restored");stashes.push(...rows);};
  if(mode!=="loaded")delete ctx.WorkspaceShortcuts;
  vm.runInContext(attach,ctx);
  const boot=vm.runInContext(init+"\ninit()",ctx);
  await settle();
  if(mode==="deferred"){
    assert.deepEqual(steps,[]);
    ctx.WorkspaceShortcuts=shortcuts;
    emit("DOMContentLoaded");
  }
  await settle();assert.ok(steps.includes("ready"),mode);
  await boot;
  if(mode==="missing"){
    assert.equal(ctx.WorkspaceDraftPersistence.isReady(),false);
    assert.equal(rec.begin(true),false);
  }else{
    assert.deepEqual(steps,["/api/bootstrap","/api/drafts","restored","ready"]);
    assert.equal(stashes[0].text,"임시 보관");assert.equal(rec.available(),true);
  }
}
''')

    def test_watch_is_scoped_to_visible_desktop_dialog_and_reports_no_input_values(self):
        self.run_case(r'''
const {ctx,rec,folder,calls,emit}=page();
wire.runInContext(ctx); // Duplicate registration must not duplicate event handlers.
rec.watch();
folder.open=true;ctx.boot.demo=true;rec.watch();
ctx.boot.demo=false;ctx.boot.window.mode="browser";rec.watch();
assert.deepEqual(calls,[]);assert.equal(rec.signal(),-1);
ctx.boot.window.mode="desktop";rec.watch();
const base=rec.signal();assert.ok(Number.isInteger(base)&&base>=0);
for(const type of ["keydown","pointerup","pointercancel","input","dragstart","compositionstart"])
  emit(type,{isTrusted:false});
assert.equal(rec.signal(),base);
for(const type of ["keydown","pointerup","pointercancel","input"])emit(type);
assert.equal(rec.signal(),base+4);
ctx.focused=false;assert.equal(rec.signal(),-1);ctx.focused=true;
ctx.document.visibilityState="hidden";assert.equal(rec.signal(),-1);ctx.document.visibilityState="visible";
ctx.now+=29999;assert.equal(rec.signal(),base+4);ctx.now++;assert.equal(rec.signal(),-1);
rec.watch();assert.ok(rec.signal()>=0);folder.open=false;assert.equal(rec.signal(),-1);
folder.open=true;rec.watch();emit("blur");assert.equal(rec.signal(),-1);
assert.deepEqual(calls,Array(3).fill('["/api/watch-input",{}]'));
''')

    def test_dirty_folder_other_dialog_and_inflight_work_block_replacement(self):
        self.run_case(r'''
const {rec,folder,elements,dialogs,ctx,status,store,saves}=page();
folder.open=true;assert.equal(rec.available(),true);
for(const [obj,key,value] of [
  [elements["folder-form"].dataset,"resume","yes"],[elements["task-name"],"value","새 업무"],
  [elements.trust,"checked",true],[elements["folder-mode-new"],"checked",false],
  [ctx,"managedRootChoice","folder"],[elements["confirm-folder"],"disabled",true],
  [elements["choose-managed"],"disabled",true],[ctx,"sessionPointerDrag",{}],[ctx,"sessionOrderSaving",true],
  [elements["browse-folder"],"disabled",true],[ctx,"hidingSessionIds",new Set(["B"])],
  [ctx.WorkspaceSessionGroups,"isSaving",()=>true],[ctx.WorkspaceSessionGroups,"isDragging",()=>true],
  [status,"bootstrap",false],[status,"pageReady",false],[status,"missing",["drafts"]],
  [store,"isReady",()=>false],[ctx.WorkspaceUpgrade,"isLocked",()=>true],
  [ctx.WorkspaceAttachments,"isUploading",()=>true],[ctx.WorkspaceWorkflow,"isSubmitting",()=>true],
  [ctx,"hasTaskOperations",()=>true],[ctx,"connectionRestarting",()=>true],
  [ctx,"restartingConnections",new Set(["B"])],
  ...["pendingSelection","chatCreation","appClosed","quitting","sending","choiceSubmission","modelChanging",
      "permissionChanging","effortChanging","connectionPreparing","attachmentPicking","pendingConfirmation"]
      .map(key=>[ctx,key,true])
]){
  const old=obj[key];obj[key]=value;
  assert.equal(rec.available(),false,key);assert.equal(rec.begin(true),false,key);
  obj[key]=old;assert.equal(rec.available(),true,key);
}
dialogs.push({open:true});assert.equal(rec.begin(true),false);
folder.open=false;assert.equal(rec.available(),false);dialogs.pop();assert.equal(rec.available(),true);
assert.deepEqual(saves,[]);
''')

    def test_ime_and_drag_suspend_watch_and_proof_until_finished(self):
        self.run_case(r'''
const {rec,folder,emit,advance}=page();
folder.open=true;rec.watch();
for(const [start,end] of [["compositionstart","compositionend"],["dragstart","drop"],["dragstart","dragend"]]){
  emit(start);assert.equal(rec.signal(),-1);assert.equal(rec.begin(true),false);
  emit(end,{isTrusted:false});assert.equal(rec.available(),false);
  emit(end);assert.ok(rec.signal()>=0);assert.equal(rec.available(),true);
}
// The application cancels native selection drags. A cancelled dragstart gets no dragend.
emit("dragstart",{defaultPrevented:true});await settle();advance(0);
assert.equal(rec.available(),true);
const laterCancelled=emit("dragstart");laterCancelled.defaultPrevented=true;await settle();advance(0);
assert.ok(rec.signal()>=0);assert.equal(rec.available(),true);
''')

    def test_real_sha256_matches_reordered_copy_and_changes_with_each_draft_component(self):
        self.run_case(r'''
const old=page(),copy=page();
for(const p of [old,copy]){
  for(const id of p===old?["B","A"]:["A","B"]){
    p.drafts.set(id,{text:id,attachments:[]});
    p.stashes.push({id,text:id,attachments:[],selectionStart:0,selectionEnd:1});
  }
}
old.drafts.set("archived",{text:"extra",attachments:[]});old.stashes.push({id:"archived",text:"excluded"});
const expected=["work","A","초안",["파일"],[["A","A",[]],["B","B",[]]],[["A","A",[],0,1],["B","B",[],0,1]]];
const hash=await old.proof(true);
assert.equal(hash,createHash("sha256").update(JSON.stringify(expected)).digest("hex"));
assert.equal(await copy.proof(),hash);
assert.deepEqual(old.saves,["draft","mode","flush"]);assert.deepEqual(copy.saves,["flush"]);
for(const [object,key,value] of [
  [copy.ctx,"text","수정"],[copy.ctx,"currentMode","chat"],[copy.ctx.active,"id","B"],
  [copy.ctx,"attachments",[]],[copy.drafts.get("B"),"text","변경"],[copy.drafts.get("A"),"attachments",["new"]],
  [copy.stashes[0],"selectionStart",1],[copy.stashes[1],"attachments",["new"]]
]){
  const prev=object[key];object[key]=value;
  const changed=await copy.proof();assert.match(changed,/^[0-9a-f]{64}$/);assert.notEqual(changed,hash);
  object[key]=prev;
}
assert.deepEqual(old.calls,[]);assert.deepEqual(copy.calls,[]);
old.emit("input");assert.equal(old.rec.proof(),"refused");
assert.deepEqual(copy.notices,[]);copy.rec.complete();assert.equal(copy.notices.length,1);
''')

    def test_debounced_drafts_survive_round_trip_without_writing_from_replacement(self):
        self.run_case(r'''
const entries=new Map(),writes=[],clone=value=>JSON.parse(JSON.stringify(value));
async function loadPage(){
  const p=page(),ctx=p.ctx;
  vm.runInContext(read("drafts.js"),ctx,{filename:"drafts.js"});
  const store=ctx.WorkspaceDraftPersistence;
  ctx.drafts=store.createMap();ctx.text="";ctx.attachments=[];
  ctx.saveDraft=()=>ctx.drafts.set("A",{text:ctx.text,attachments:ctx.attachments});
  store.attach({
    selected:()=>"A",stashes:()=>p.stashes,restoreStashes:rows=>p.stashes.push(...rows),
    restoreCurrent:id=>{const d=ctx.drafts.get(id);ctx.text=d.text;ctx.attachments=[...d.attachments];},
    api:async(path,body)=>{
      assert.equal(path,"/api/drafts");
      if(!body)return {entries:clone([...entries.values()]),selectedId:"A"};
      writes.push(body.id);
      entries.set(body.id,clone({...body,revision:body.revision+1}));
      return {revision:body.revision+1};
    }
  });
  assert.equal(p.rec.begin(true),false);
  await store.load();
  return p;
}
const old=await loadPage();
old.ctx.text="미전송 질문";old.ctx.attachments=["첨부.csv"];
old.stashes.push({id:"B",text:"임시 보관",attachments:[],selectionStart:1,selectionEnd:2});
old.ctx.drafts.set("B",{text:"다른 초안",attachments:[]});
assert.equal(old.ctx.WorkspaceDraftPersistence.hasPending(),true);
const before=await old.proof(true);
assert.match(before,/^[0-9a-f]{64}$/);assert.deepEqual(writes,["B","A"]);
const copy=await loadPage();
assert.equal(await copy.proof(false),before);
assert.deepEqual(writes,["B","A"]);assert.equal(old.rec.proof(),before);
''')

    def test_edits_and_pending_writes_during_flush_or_digest_refuse_handoff(self):
        self.run_case(r'''
for(const stage of ["flush","digest"]){
  for(const change of [p=>p.emit("input"),p=>p.store.hasPending=()=>true,p=>p.dialogs.push({open:true})]){
    const p=page(),gate=deferred();
    if(stage==="flush")p.store.flush=()=>gate.promise;
    else p.ctx.crypto.subtle.digest=()=>gate.promise;
    assert.ok(p.rec.begin(true));await settle();assert.equal(p.rec.proof(),"pending");
    change(p);gate.resolve(new ArrayBuffer(32));await settle();assert.equal(p.rec.proof(),"refused");
  }
}
''')

    def test_late_older_attempt_cannot_replace_newer_result(self):
        self.run_case(r'''
for(const reject of [false,true]){
  const p=page(),first=deferred(),initial=p.ctx.crypto.subtle.digest;
  p.ctx.crypto.subtle.digest=()=>first.promise;assert.ok(p.rec.begin(true));await settle();
  p.ctx.text="편집";p.emit("input");p.ctx.crypto.subtle.digest=initial;
  const current=await p.proof();assert.match(current,/^[0-9a-f]{64}$/);
  if(reject)first.reject(Error("late"));else first.resolve(new ArrayBuffer(32));
  await settle();assert.equal(p.rec.proof(),current);
}
''')

    def test_failed_flush_missing_crypto_and_utf8_size_limit_fail_closed(self):
        self.run_case(r'''
let attempted=false;
for(const setup of [
  p=>p.store.flush=async()=>{throw Error("write failed");},
  p=>p.ctx.crypto=undefined,
  p=>{p.ctx.text="글".repeat(840000);p.ctx.crypto.subtle.digest=()=>{attempted=true;return new ArrayBuffer(32);};}
]){
  const p=page();setup(p);
  assert.equal(await p.proof(true),"refused");assert.deepEqual(p.notices,[]);assert.deepEqual(p.calls,[]);
}
assert.equal(attempted,false);
''')

    def test_silent_late_changes_and_expired_or_cancelled_snapshots_are_never_reused(self):
        self.run_case(r'''
const p=page(),rec=p.rec;
assert.match(await p.proof(true),/^[0-9a-f]{64}$/);
p.ctx.attachments.push("late-upload");
assert.equal(rec.proof(),"refused");
const valid=await p.proof(true);assert.match(valid,/^[0-9a-f]{64}$/);
p.advance(29999);assert.equal(rec.proof(),valid);
p.advance(1);assert.notEqual(rec.proof(),valid);
assert.equal(p.timers.size,0);
assert.equal(await p.proof(),valid);rec.clear();
assert.notEqual(rec.proof(),valid);assert.equal(p.timers.size,0);
const gate=deferred();p.store.flush=()=>gate.promise;
assert.ok(rec.begin(true));rec.clear();gate.resolve();await settle();
assert.notEqual(rec.proof(),"pending");assert.notEqual(rec.proof(),valid);assert.equal(p.timers.size,0);
''')


if __name__ == "__main__":
    unittest.main()
