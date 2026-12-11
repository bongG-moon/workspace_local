// Observation fixture regression only; does not launch a browser or inject input.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const windowEvents=new Map(),documentEvents=new Map(),tasks=[];
let area=null,observed=0,disconnected=0,now=0;
class Element { constructor(){this.tagName='DIV';this.id='';this.classList=[];this.parentElement=null;} }
class Observer {constructor(callback){this.callback=callback;} observe(target){assert.equal(target,area);observed++;}disconnect(){disconnected++;}}
const document={readyState:'loading',hidden:false,hasFocus:()=>true,
  getElementById:id=>id==='conversation'?area:null,
  addEventListener:(name,callback)=>documentEvents.set(name,callback)};
const window={addEventListener:(name,callback)=>windowEvents.set(name,callback)};
const context={window,document,Element,MutationObserver:Observer,performance:{now:()=>++now},
  getSelection:()=>({isCollapsed:true,rangeCount:0}),
  setInterval:()=>1,setTimeout:callback=>{tasks.push(callback);return tasks.length;},
  queueMicrotask:callback=>callback()};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'freeze-stream-observer.js'),'utf8'),context);
assert.equal(observed,0,'document-created observation must tolerate no conversation yet');
area={querySelectorAll:()=>[{},{}]};
document.readyState='interactive';documentEvents.get('DOMContentLoaded')();
assert.equal(observed,1);
assert.equal(window.AXFreezeStreamAudit.take().messageCount,2);
window.AXFreezeStreamAudit.take();assert.equal(observed,1,'taking snapshots must not install more observers');
const event={target:new Element(),defaultPrevented:false,isTrusted:true};
windowEvents.get('dragstart')(event);
assert.equal(tasks.length,1,'post-dispatch check must use a later task');
event.defaultPrevented=true;tasks.shift()();
const result=window.AXFreezeStreamAudit.take();
assert.equal(result.auditVersion,2);
assert.equal(result.events.find(row=>row.kind==='dragstart_after_dispatch').defaultPrevented,true);
area={querySelectorAll:()=>[{}]};
assert.equal(window.AXFreezeStreamAudit.take().messageCount,1);
assert.equal(observed,2);assert.equal(disconnected,1);
console.log('Observer dispatch and delayed DOM attachment regressions passed.');
