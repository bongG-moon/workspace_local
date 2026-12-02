// Isolated observer contract tests, not browser/native input validation.
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function fixture(){
  const listeners=new Map(),rect={x:10,y:10,width:100,height:30};
  const row={dataset:{sessionId:'s2'}},body={tabIndex:0,focus(){document.activeElement=this;},closest(){return null;}};
  const target={id:'',nodeType:1,isConnected:true,disabled:false,classList:{contains(name){return name==='session-title-button';}},
    closest(selector){return selector==='[data-session-id]'?row:this;},matches(){return false;},getBoundingClientRect(){return {...rect};}};
  const nodes={'folder-dialog':{open:false},'settings-dialog':{open:false},conversation:{}};
  const document={body,activeElement:target,hasFocus(){return true;},getElementById(id){return nodes[id];},querySelector(){return target;},querySelectorAll(){return [];}};
  const context={console,document,active:{id:'s1',messages:[],state:'idle'},pendingSelection:null,sessionPointerDrag:null,sessionDragId:null,pressedListButton:null,
    performance:{now:()=>10,clearResourceTimings(){}},MutationObserver:class{observe(){}disconnect(){}},PerformanceObserver:class{observe(){}disconnect(){}},
    addEventListener(kind,callback){if(!listeners.has(kind))listeners.set(kind,[]);listeners.get(kind).push(callback);}};
  context.window=context;vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname,'product-short-click-native.js'),'utf8'),context);
  const emit=(kind,extra={})=>{for(const listener of listeners.get(kind)||[])listener({button:0,buttons:kind.endsWith('down')?1:0,target,isTrusted:true,timeStamp:10,clientX:20,clientY:20,...extra});};
  return {audit:context.productClickAudit,emit,target,rect,document};
}
{
  const f=fixture();f.audit.configureKeyboardTransition('Escape');
  assert.equal(f.audit.transitionSnapshot().down,0);f.emit('keydown',{key:'Escape'});f.emit('keyup',{key:'Escape'});
  let s=f.audit.transitionSnapshot();assert.equal(s.down,1);assert.equal(s.up,1);assert.equal(s.unexpected,0);
  f.emit('keydown',{key:'PRIVATE_PAYLOAD_MUST_NOT_BE_RECORDED'});s=f.audit.transitionSnapshot();assert.equal(s.unexpected,1);
  assert.equal(JSON.stringify(s).includes('PRIVATE_PAYLOAD'),false);
  assert.throws(()=>f.audit.configureKeyboardTransition('Shift'));
}
{
  const f=fixture();assert.throws(()=>f.audit.configureKeyboardTransition('Tab'));f.audit.configureKeyboardTransition('Enter');
  assert.equal(f.audit.transitionNeutralFocus().neutralFocus,true);assert.equal(f.document.activeElement,f.document.body);
}
{
  const f=fixture();f.audit.arm({selector:'title'});f.rect.x+=8;f.emit('pointerdown');assert.equal(f.audit.take().audit.targetMoved,true);
  f.audit.arm({selector:'title'});for(const kind of ['pointerdown','mousedown','pointerup','mouseup','click'])f.emit(kind);
  f.rect.x+=8;assert.equal(f.audit.take().audit.targetMoved,false); // Changes after click are not input-target drift.
  f.audit.arm({selector:'title'});f.target.isConnected=false;assert.equal(f.audit.take().audit.targetMoved,true);
}
console.log('keyboard transition observer: 3 groups passed (synthetic observer only)');
