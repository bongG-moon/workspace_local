"use strict";

// A background ending is read only when its own rendered summary is visible.
// Independent of foreground result receipts and the desktop notification inbox.
globalThis.WorkspaceBackgroundReceipts = (() => {
  const area=$("work-area"),conversation=$("conversation"),visibleSince=new Map(),pending=new Map(),retryAfter=new Map();
  let frame=null,dwell=null,observer=null,resize=null,observed=new Set(),viewId=null,viewGeneration=-1;
  const validId=value=>typeof value==="string"&&/^[a-f0-9]{64}$/.test(value);
  function cancelDwell(){if(dwell!==null)clearTimeout(dwell);dwell=null;}
  function unwatch(){observer?.disconnect();resize?.disconnect();observed.clear();}
  function reset(){
    cancelDwell();visibleSince.clear();unwatch();viewId=null;viewGeneration=-1;
    if(frame!==null)cancelAnimationFrame(frame);frame=null;
  }
  function contextVisible(){
    return !appClosed&&!!active&&!pendingSelection&&document.visibilityState==="visible"&&document.hasFocus?.()===true&&
      !$("task-view").hidden&&!conversation.hidden&&!secondaryViewOpen()&&
      !document.querySelector("dialog[open]")&&!globalThis.WorkspaceUpgrade?.isLocked?.();
  }
  function inView(node){
    if(!node?.isConnected||!node.getBoundingClientRect)return false;
    const box=node.getBoundingClientRect(),clip=area.getBoundingClientRect();
    const top=Math.max(box.top,clip.top,0),bottom=Math.min(box.bottom,clip.bottom,globalThis.innerHeight||Infinity);
    const left=Math.max(box.left,clip.left,0),right=Math.min(box.right,clip.right,globalThis.innerWidth||Infinity);
    if(box.height<=0||box.width<=0||bottom-top<Math.min(24,box.height)||right-left<Math.min(24,box.width))return false;
    const hit=document.elementFromPoint?.((left+right)/2,(top+bottom)/2);
    return !document.elementFromPoint||!!hit&&(hit===node||node.contains(hit));
  }
  function targets(){
    const records=new Map((globalThis.WorkspaceBackgroundTasks?.records(active)||[])
      .filter(row=>["completed","error","cancelled"].includes(row.state)&&validId(row.completionReceipt?.id)&&row.completionReceipt.seen===false)
      .map(row=>[row.completionReceipt.id,row]));
    const result=new Map();
    for(const card of conversation.children){
      const id=card.dataset?.backgroundReceiptId,record=records.get(id);
      if(!record||!card.classList.contains("background-task-card")||card.dataset.state!==record.state||card.dataset.backgroundReceiptSeen!=="false")continue;
      const summary=card.querySelector("summary");if(summary)result.set(id,summary);
    }
    return result;
  }
  function watch(nodes){
    const next=new Set(nodes);
    if(next.size===observed.size&&[...next].every(node=>observed.has(node)))return;
    unwatch();observed=next;
    if(!next.size)return;
    if(globalThis.IntersectionObserver){observer ||= new IntersectionObserver(changed,{root:area,threshold:[0,.1,1]});for(const node of next)observer.observe(node);}
    if(globalThis.ResizeObserver){resize ||= new ResizeObserver(changed);resize.observe(area);for(const node of next)resize.observe(node);}
  }
  async function acknowledge(id,receiptIds){
    const request={receiptIds};pending.set(id,request);
    try{
      const reply=await api("/api/session/background-read",{id,receiptIds});
      if(reply?.id!==id||!Array.isArray(reply.backgroundTasks))throw new Error("Invalid background receipt reply");
      const seen=new Set(reply.backgroundTasks.filter(row=>row.completionReceipt?.seen===true).map(row=>row.completionReceipt.id));
      if(!receiptIds.every(key=>seen.has(key)))throw new Error("Background read was not saved");
      retryAfter.delete(id);globalThis.WorkspaceBackgroundTasks?.acknowledge(id,receiptIds,reply);
    }catch(_){
      // Saving failures keep badges unread. Retry on ordinary visibility or
      // snapshot changes after backoff, without a polling timer.
      retryAfter.set(id,Date.now()+5000);
      while(retryAfter.size>256)retryAfter.delete(retryAfter.keys().next().value);
    }finally{
      if(pending.get(id)===request)pending.delete(id);
      changed();
    }
  }
  function check(){
    frame=null;cancelDwell();
    if(viewId!==active?.id||viewGeneration!==selectionGeneration){visibleSince.clear();viewId=active?.id||null;viewGeneration=selectionGeneration;}
    if(!contextVisible()){visibleSince.clear();unwatch();return;}
    const candidates=targets();watch(candidates.values());
    if(pending.has(viewId)||Date.now()<(retryAfter.get(viewId)||0)){visibleSince.clear();return;}
    const now=Date.now(),visible=new Set(),ready=[];
    let nextAt=Infinity;
    for(const [id,node]of candidates){
      if(!inView(node))continue;visible.add(id);
      let previous=visibleSince.get(id);
      if(!previous||previous.node!==node){previous={node,since:now};visibleSince.set(id,previous);}
      const due=previous.since+300;
      if(due<=now)ready.push(id);else nextAt=Math.min(nextAt,due);
    }
    for(const id of visibleSince.keys())if(!visible.has(id))visibleSince.delete(id);
    if(ready.length){void acknowledge(viewId,ready.slice(0,80));return;}
    if(nextAt<Infinity)dwell=setTimeout(()=>{dwell=null;changed();},Math.max(1,nextAt-now));
  }
  function changed(){if(frame===null)frame=requestAnimationFrame(check);}
  area.addEventListener("scroll",changed,{passive:true});
  globalThis.addEventListener?.("focus",changed);
  globalThis.addEventListener?.("blur",()=>{visibleSince.clear();cancelDwell();changed();});
  globalThis.addEventListener?.("resize",changed,{passive:true});
  document.addEventListener("visibilitychange",()=>{visibleSince.clear();cancelDwell();changed();});
  document.addEventListener("close",changed,true);document.addEventListener("toggle",changed,true);
  globalThis.addEventListener?.("pagehide",reset);
  return {changed,reset};
})();
