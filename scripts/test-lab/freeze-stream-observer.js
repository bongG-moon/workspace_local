(() => {
  if (window.AXFreezeStreamAudit) return;
  const events = [], counts = {}, started = performance.now();
  let dropped = 0, beats = 0, mutations = 0, maxGap = 0, lastBeat = started;
  function targetInfo(node) {
    const element = node instanceof Element ? node : node?.parentElement;
    return element ? {tag:element.tagName,id:element.id || null,
      classes:[...element.classList].slice(0,8),
      ancestors:[...function*(){let x=element;for(let i=0;x&&i<5;i++,x=x.parentElement)yield {tag:x.tagName,id:x.id||null,classes:[...x.classList].slice(0,6)};}()]} : null;
  }
  function put(kind, data={}) {
    counts[kind]=(counts[kind]||0)+1;
    if(events.length>=4096){dropped++;return;}
    events.push({kind,at:performance.now(),...data});
  }
  for(const kind of ['pointerdown','pointerup','pointercancel','mousedown','mouseup','click','dragstart','drop','dragend','lostpointercapture']) {
    window.addEventListener(kind,e=>{
      const row={eventTime:e.timeStamp,trusted:e.isTrusted,button:e.button,buttons:e.buttons,
        x:e.clientX,y:e.clientY,target:targetInfo(e.target),defaultPrevented:e.defaultPrevented};
      put(kind,row);
      // A microtask can run between native-dispatched event listeners. A new
      // task observes cancellation after the whole dispatch has completed.
      if(kind==='dragstart')setTimeout(()=>put('dragstart_after_dispatch',{...row,defaultPrevented:e.defaultPrevented}),0);
    },{capture:true,passive:true});
  }
  document.addEventListener('selectionchange',()=>{const s=getSelection();put('selectionchange',{
    collapsed:s?.isCollapsed,rangeCount:s?.rangeCount,anchor:targetInfo(s?.anchorNode),focus:targetInfo(s?.focusNode)});},{passive:true});
  setInterval(()=>{const now=performance.now();maxGap=Math.max(maxGap,now-lastBeat);lastBeat=now;beats++;},250);
  let observedArea=null, observer=null;
  function attachArea(){
    const area=document.getElementById('conversation');
    if(!area || area===observedArea)return;
    observer?.disconnect();observedArea=area;
    observer=new MutationObserver(rows=>{mutations+=rows.length;});
    observer.observe(area,{subtree:true,childList:true,characterData:true});
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',attachArea,{once:true});
  else attachArea();
  window.AXFreezeStreamAudit=Object.freeze({take(){const s=getSelection(),area=document.getElementById('conversation');attachArea();return {
    auditVersion:2,now:performance.now(),started,beats,maxGap,mutations,dropped,counts:{...counts},events:events.splice(0),
    focused:document.hasFocus(),hidden:document.hidden,selectionCollapsed:s?.isCollapsed,
    messageCount:area?.querySelectorAll('.message').length||0,
    activeSession:typeof active==='undefined'?null:active?.id,
    state:typeof active==='undefined'?null:active?.state,
    streamCount:typeof streaming==='undefined'?null:streaming.size,
    inputValueLength:document.getElementById('prompt')?.value?.length||0
  };}});
})();
