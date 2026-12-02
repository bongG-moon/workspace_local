'use strict';
// Synthetic privacy/lifetime tests only. Does not open an app or send OS input.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const source=fs.readFileSync(__dirname+'/dom-audit.js','utf8');
const marker='/*AX_CLICK_TRACE_KEYS*/false';
assert.equal(source.split(marker).length,2);
function fixture(enabled) {
  const handlers=new Map(),timers=new Map();let time=0;
  class Element {
    constructor(){this.tagName='INPUT';this.id='private-input';this.isConnected=true;this.disabled=false;this.classList={contains:()=>false};}
    closest(){return this;}
    get value(){throw Error('private value read');}
    get textContent(){throw Error('private content read');}
  }
  const context={Element,Date,Math,Set,performance:{now:()=>++time,timeOrigin:0},document:{hasFocus:()=>true,hidden:false},
    setTimeout(fn){timers.set(1,fn);return 1;},clearTimeout(id){timers.delete(id);},
    addEventListener(kind,fn){if(!handlers.has(kind))handlers.set(kind,new Set());handlers.get(kind).add(fn);},
    removeEventListener(kind,fn){handlers.get(kind)?.delete(fn);}};
  context.window=context;context.globalThis=context;vm.createContext(context);
  vm.runInContext(enabled===undefined ? source : source.replace(marker,enabled ? 'true' : 'false'),context);
  const target=new Element();
  function send(kind,key) {
    const event={key,target,timeStamp:1,isTrusted:true,repeat:false,isComposing:false,defaultPrevented:false,
      preventDefault(){throw Error('event canceled');},stopPropagation(){throw Error('event propagation changed');}};
    for(const name of ['code','keyCode','which','data','charCode'])Object.defineProperty(event,name,{get(){throw Error('private key metadata read: '+name);}});
    for(const fn of handlers.get(kind)||[])fn(event);
  }
  return {audit:context.AXClickTrace,handlers,timers,send};
}
let off=fixture();
for(const name of ['keydown','keyup','compositionstart','compositionend'])assert(!off.handlers.has(name));
off.send('keydown','Escape');off.send('compositionstart','private');
assert.equal(off.audit.take().events.length,0);assert.equal(off.audit.take().keyBoundary.enabled,false);
off.audit.stop();
let on=fixture(true);
for(const key of ['Escape','Shift','Enter'])for(const kind of ['keydown','keyup'])on.send(kind,key);
let sample=on.audit.take();assert.equal(sample.events.length,6);
assert.deepEqual(sample.events.map(e=>e.key).join(','),'Escape,Escape,Shift,Shift,Enter,Enter');
assert(sample.events.every(e=>e.target.id===null));assert.equal(sample.keyBoundary.enabled,true);
const observed=sample.observed;
for(let i=0;i<10000;i++)for(const key of ['a','한','Tab','Dead','Process','F8','F9','private-secret'])on.send('keydown',key);
sample=on.audit.take();assert.equal(sample.observed,observed);assert.equal(sample.events.length,0);
assert(!JSON.stringify(sample).includes('private-secret'));
for(let i=0;i<5000;i++){on.send('compositionstart','private');on.send('compositionend','private');}
sample=on.audit.take();assert.equal(sample.events.length,0);assert.equal(sample.keyBoundary.compositionStarts,5000);assert.equal(sample.keyBoundary.compositionEnds,5000);
assert.equal(sample.keyBoundary.contentsCollected,false);assert.equal(sample.observed,observed);
for(let i=0;i<5000;i++)on.send(i%2?'keyup':'keydown','Enter');
sample=on.audit.take();assert.equal(sample.events.length,2048);assert.equal(sample.dropped,2952);
assert.equal(on.audit.take().events.length,0);
on.audit.stop();assert.equal([...on.handlers.values()].reduce((n,s)=>n+s.size,0),0);assert.equal(on.timers.size,0);
on.send('keydown','Escape');on.send('compositionstart','private');
assert.equal(on.audit.take().events.length,0);assert.equal(on.audit.take().keyBoundary.compositionStarts,5000);
on=fixture(true);[...on.timers.values()][0]();assert.equal(on.audit.take().active,false);assert.equal(on.audit.take().listeners,0);
assert.equal(fixture().audit.take().keyBoundary.enabled,false);
console.log(JSON.stringify({passed:true,defaultOff:true,allowedKeyEvents:6,nonAllowlistedEventsRejected:80000,
  compositionCountsOnly:true,capacity:2048,overflow:2952,cleanup:true,physicalInputTest:false}));
