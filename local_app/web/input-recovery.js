"use strict";

// No key values, pointer coordinates, draft data or business identifiers are
// sent to the tray or diagnostic tool. The native host compares two transient
// fingerprints from the same app origin before retiring the original view.
globalThis.WorkspaceInputRecovery=(()=>{
  let hooks, stamp=0, watchUntil=0, composing=false, dragging=false;
  let result="", generation=0, revision=0, snapshot=null, expire=null;
  const folder=()=>document.getElementById("folder-dialog");
  function watch(){
    if(!hooks?.desktop()||!folder()?.open)return;
    watchUntil=Date.now()+30000;
    void hooks.arm().catch(()=>{});
  }
  function healthyInput(event){
    if(!event.isTrusted)return;
    ++stamp;
    if(event.type==="compositionstart")composing=true;
    if(event.type==="compositionend")composing=false;
    if(event.type==="dragstart"&&!event.defaultPrevented){
      const current=dragging={};
      // A prevented dragstart (e.g. selecting response text) gets no dragend.
      const cancelled=()=>{if(dragging===current&&event.defaultPrevented)dragging=false;};
      queueMicrotask(cancelled);
      setTimeout(cancelled,0);
    }
    if(event.type==="dragend"||event.type==="drop")dragging=false;
  }
  function attach(value){
    if(hooks)return;
    hooks=value;
    for(const event of ["input","pointerup","pointercancel","keydown","dragstart","dragend","drop","compositionstart","compositionend"])
      document.addEventListener(event,healthyInput,true);
    globalThis.addEventListener("blur",()=>{watchUntil=0;++stamp;});
  }
  function safe(){
    const store=globalThis.WorkspaceDraftPersistence;
    const status=globalThis.WorkspaceStartupHealth?.snapshot();
    return !!(hooks&&status?.bootstrap&&status.pageReady&&!status.missing.length&&store?.isReady()&&
      !composing&&!dragging&&!globalThis.WorkspaceUpgrade?.isLocked?.()&&hooks.safe()&&
      [...document.querySelectorAll("dialog[open]")].every(item=>item===folder()&&hooks.blankFolder()));
  }
  function signal(){
    return Date.now()<watchUntil&&document.hasFocus()&&document.visibilityState==="visible"&&
      folder()?.open&&!composing&&!dragging ? stamp : -1;
  }
  async function prepare(ticket,save){
    try{
      const store=globalThis.WorkspaceDraftPersistence;
      if(!safe())throw Error();
      const change=stamp;
      if(save)hooks.save();
      await store.flush();
      if(ticket!==generation)return;
      if(!safe()||store.hasPending()||change!==stamp)throw Error();
      const state=JSON.stringify(hooks.state());
      const payload=new TextEncoder().encode(state);
      if(payload.length>2500000)throw Error();
      const digest=await crypto.subtle.digest("SHA-256",payload);
      if(ticket!==generation)return;
      if(stamp!==change||store.hasPending()||!safe())throw Error();
      snapshot=state;
      revision=change;
      result=Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,"0")).join("");
    }catch{if(ticket===generation)result="refused";}
  }
  function clear(){
    ++generation;
    clearTimeout(expire);
    expire=null;snapshot=null;result="refused";
  }
  function begin(save){
    clear();
    if(!safe())return false;
    expire=setTimeout(clear,30000);
    expire?.unref?.();
    result="pending";
    void prepare(++generation,save);
    return true;
  }
  function proof(){
    if(result==="pending")return result;
    return safe()&&!globalThis.WorkspaceDraftPersistence.hasPending()&&revision===stamp&&
      snapshot!==null&&JSON.stringify(hooks.state())===snapshot?result:"refused";
  }
  function complete(){
    clear();
    if(hooks)hooks.notice("화면 입력을 복구했어요. 진행 중이던 업무는 그대로 유지됩니다.");
  }
  return {attach,watch,signal,begin,proof,clear,complete,available:safe};
})();
