'use strict';
// Deterministic observer capacity/privacy/lifetime tests. No physical-input claim.
const fs=require('fs'),vm=require('vm'),assert=require('assert'),{performance}=require('perf_hooks');
const source=fs.readFileSync(__dirname+'/dom-audit.js','utf8');
function fixture(){
  const handlers=new Map(),timers=new Map();let nextTimer=0;
  class Element {constructor(){this.tagName='BUTTON';this.id='private-work-name';this.isConnected=true;this.disabled=false;this.classList={contains:()=>false};}closest(){return this;}get textContent(){throw Error('Private text must not be read');}get value(){throw Error('Private input must not be read');}}
  const context={Element,performance,Date,Math,Set,document:{hasFocus:()=>true,hidden:false},
    setTimeout(fn){const id=++nextTimer;timers.set(id,fn);return id;},clearTimeout(id){timers.delete(id);},
    addEventListener(kind,fn){if(!handlers.has(kind))handlers.set(kind,new Set());handlers.get(kind).add(fn);},
    removeEventListener(kind,fn){handlers.get(kind)?.delete(fn);}};
  context.window=context;context.globalThis=context;vm.createContext(context);vm.runInContext(source,context);
  const element=new Element();
  return {context,handlers,timers,send(kind,button=0){const event={target:element,button,buttons:kind.endsWith('up')?0:1,pointerId:1,pointerType:'mouse',isTrusted:false,clientX:5,clientY:7,timeStamp:performance.now(),defaultPrevented:false};for(const fn of handlers.get(kind)||[])fn(event);}};
}
let f=fixture();for(let i=0;i<5000;i++)f.send('pointerdown');
let batch=f.context.AXClickTrace.take();assert.equal(batch.events.length,2048);assert.equal(batch.dropped,2952);assert.equal(batch.observed,5000);assert.equal(batch.events[0].target.id,null);assert.equal(f.context.AXClickTrace.take().events.length,0);
f.send('pointerdown',2);assert.equal(f.context.AXClickTrace.take().events.length,0);
f.send('pointerup');assert.equal(f.context.AXClickTrace.take().events.length,1);
f.context.AXClickTrace.stop();assert.equal([...f.handlers.values()].reduce((n,s)=>n+s.size,0),0);assert.equal(f.timers.size,0);f.send('pointerdown');assert.equal(f.context.AXClickTrace.take().events.length,0);
f=fixture();[...f.timers.values()][0]();assert.equal(f.context.AXClickTrace.take().active,false);assert.equal(f.context.AXClickTrace.take().listeners,0);
if(global.gc)global.gc();const before=process.memoryUsage().heapUsed;let maxBatch=0;
for(let round=0;round<100;round++){
  f=fixture();for(let i=0;i<10000;i++)f.send(i%2?'pointerup':'pointerdown');
  batch=f.context.AXClickTrace.take();maxBatch=Math.max(maxBatch,batch.events.length);assert.equal(batch.events.length,2048);
  f.context.AXClickTrace.stop();assert.equal(f.context.AXClickTrace.take().listeners,0);
}
f=null;batch=null;if(global.gc)global.gc();const after=process.memoryUsage().heapUsed;
assert(after-before<8*1024*1024,'Observer contexts appear retained across dispose');
console.log(JSON.stringify({passed:true,syntheticEvents:1000000,cycles:100,capacity:2048,maxBatch,heapBefore:before,heapAfter:after,heapDelta:after-before,physicalInputTest:false}));
