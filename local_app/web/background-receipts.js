"use strict";

// A background ending is read only when its own rendered summary is visible.
// Independent of foreground result receipts and the desktop notification inbox.
globalThis.WorkspaceBackgroundReceipts = (() => {
  const area=$("work-area"),conversation=$("conversation"),visibleSince=new Map(),pending=new Map(),retryAfter=new Map();
  const jump=$("background-jump"),states={completed:"완료",error:"실패",cancelled:"취소"};
  let destination=null;
  let frame=null,dwell=null,observer=null,resize=null,observed=new Set(),viewId=null,viewGeneration=-1;
  const validId=value=>typeof value==="string"&&/^[a-f0-9]{64}$/.test(value);
  function cancelDwell(){if(dwell!==null)clearTimeout(dwell);dwell=null;}
  function unwatch(){observer?.disconnect();resize?.disconnect();observed.clear();}
  function reset(){
    cancelDwell();visibleSince.clear();unwatch();showJump(null);viewId=null;viewGeneration=-1;
    if(frame!==null)cancelAnimationFrame(frame);frame=null;
  }
  function contextVisible(){
    return !appClosed&&!!active&&!pendingSelection&&document.visibilityState==="visible"&&document.hasFocus?.()===true&&
      !$("task-view").hidden&&!conversation.hidden&&!secondaryViewOpen()&&
      !document.querySelector("dialog[open]")&&!globalThis.WorkspaceUpgrade?.isLocked?.();
  }
  // Zero means readable. A signed offset is a candidate above/below the
  // viewport. Hidden and occluded summaries are neither readable nor targets.
  function position(node,clip){
    if(!node.isConnected)return null;
    const box=node.getBoundingClientRect(),start=Math.max(clip.top,0),end=Math.min(clip.bottom,globalThis.innerHeight||Infinity);
    const left=Math.max(box.left,clip.left,0),right=Math.min(box.right,clip.right,globalThis.innerWidth||Infinity);
    if(end-start<Math.min(24,box.height)||box.height<=0||box.width<=0||right-left<Math.min(24,box.width))return null;
    const top=Math.max(box.top,start),bottom=Math.min(box.bottom,end),needed=Math.min(24,box.height);
    if(bottom-top<needed)return box.top<start?box.bottom-start-needed:box.top-end+needed;
    const hit=document.elementFromPoint?.((left+right)/2,(top+bottom)/2);
    return !document.elementFromPoint||hit&&(hit===node||node.contains(hit))?0:null;
  }
  function targets(){
    const records=new Map((globalThis.WorkspaceBackgroundTasks?.records(active)||[])
      .filter(row=>["completed","error","cancelled"].includes(row.state)&&validId(row.completionReceipt?.id)&&row.completionReceipt.seen===false)
      .map(row=>[row.completionReceipt.id,row]));
    const result=new Map();
    if(!records.size)return result;
    // Inspect only our top-level cards and the dedicated earlier-results
    // section. Markup inside a rendered message cannot acknowledge a receipt.
    const cards=[...conversation.children];
    const earlier=cards.find(node=>node.classList.contains("background-earlier-results"));
    if(earlier)cards.push(...earlier.children);
    for(const card of cards){
      if(card.classList.contains("agent-group")){
        // Folded summaries explicitly show the terminal counts. When open,
        // only the individual rows that were actually visible can be read.
        const group=card.querySelector(":scope > details");
        if(!group)continue;
        for(const row of group.querySelectorAll(":scope > details.agent-row")){
          const id=row.dataset.backgroundReceiptId,record=records.get(id);
          if(!record||row.dataset.state!==record.state||row.dataset.backgroundReceiptSeen!=="false"||
             card.dataset.runId!==record.runId)continue;
          const node=(group.open?row:group).querySelector(":scope > summary");
          if(node)result.set(id,{node,record});
        }
        continue;
      }
      const id=card.dataset?.backgroundReceiptId,record=records.get(id);
      if(!record||!card.classList.contains("background-task-card")||card.dataset.state!==record.state||card.dataset.backgroundReceiptSeen!=="false")continue;
      const node=card.querySelector("summary");if(node)result.set(id,{node,record});
    }
    return result;
  }
  function showJump(next,count=0){
    if(!next){
      if(destination){jump.hidden=true;jump.textContent="";jump.removeAttribute("aria-label");destination=null;}
      return;
    }
    const {id,node,record,offset}=next,arrow=offset<0?"↑":"↓";
    const title=count>1?"백그라운드 결과":record.description||"백그라운드 작업";
    const status=count>1?count+"건":states[record.state],label=arrow+" "+title+" "+status;
    if(destination?.node===node&&destination.id===id&&destination.label===label&&destination.session===viewId&&destination.generation===viewGeneration)return;
    destination={id,node,label,session:viewId,generation:viewGeneration};
    const name=document.createElement("span");
    name.textContent=title;
    jump.replaceChildren(arrow+" ",name," "+status);
    jump.setAttribute("aria-label",label+" 위치로 이동");
    jump.hidden=false;
  }
  jump.onclick=event=>{
    const target=destination;
    changed();
    if(!target||!contextVisible()||target.session!==active.id||target.generation!==selectionGeneration)return;
    const node=targets().get(target.id)?.node;
    if(node!==target.node||!position(node,area.getBoundingClientRect()))return;
    // Only the transcript moves. The existing dwell check handles the read
    // after arrival, including when the user immediately switches tasks.
    globalThis.WorkspaceStream?.pause();
    const box=node.getBoundingClientRect(),clip=area.getBoundingClientRect();
    area.scrollTop+=(box.top+box.bottom-clip.top-clip.bottom)/2;
    if(event.detail===0)node.focus({preventScroll:true});
    if(!globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches)
      node.animate?.([{backgroundColor:"var(--accent-tint)"},{backgroundColor:"transparent"}],{duration:1100});
  };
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
    if(!contextVisible()){visibleSince.clear();unwatch();showJump(null);return;}
    const candidates=targets();watch(Array.from(candidates.values(),entry=>entry.node));
    const now=Date.now(),visible=new Set(),ready=[];
    const blocked=pending.has(viewId)||now<(retryAfter.get(viewId)||0);
    const clip=candidates.size?area.getBoundingClientRect():null;
    let nextAt=Infinity,nearest=null,count=0;
    for(const [id,{node,record}]of candidates){
      const offset=position(node,clip);
      if(offset===null)continue;
      if(offset!==0){
        count++;
        if(!nearest||Math.abs(offset)<Math.abs(nearest.offset)||offset<0&&offset===-nearest.offset)
          nearest={id,node,record,offset};
        continue;
      }
      if(blocked)continue;
      visible.add(id);
      let previous=visibleSince.get(id);
      if(!previous||previous.node!==node){previous={node,since:now};visibleSince.set(id,previous);}
      const due=previous.since+300;
      if(due<=now)ready.push(id);else nextAt=Math.min(nextAt,due);
    }
    showJump(nearest,count);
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
